from typing import Literal, Optional

from pydantic import model_validator
from sqlmodel import Field, SQLModel

from app.models.channels import INSTAGRAM, WHATSAPP
from app.models.ids import Id
from app.utils.node_catalog import NODE_CATALOG, saved_names_used

FlowStatus = Literal["draft", "live"]
FlowChannel = Literal["whatsapp", "instagram"]
CHANNEL_LABEL = {WHATSAPP: "WhatsApp", INSTAGRAM: "Instagram"}


class Position(SQLModel):
    x: float
    y: float


class FlowNode(SQLModel):
    id: str
    type: str
    position: Position
    properties: dict = {}


class FlowEdge(SQLModel):
    id: str
    source: str
    source_port: str = "out"
    target: str


class FlowGraph(SQLModel):
    nodes: list[FlowNode]
    edges: list[FlowEdge] = []

    @model_validator(mode="after")
    def check_graph(self) -> "FlowGraph":
        specs, ports = {}, {}
        for node in self.nodes:
            if node.id in specs:
                raise ValueError(f"duplicate node id {node.id!r}")
            spec = NODE_CATALOG.get(node.type)
            if spec is None:
                raise ValueError(f"unknown node type {node.type!r}")
            node.properties = spec.properties.model_validate(node.properties).model_dump()
            specs[node.id] = spec
            ports[node.id] = spec.ports(node.properties)

        if sum(spec.kind == "trigger" for spec in specs.values()) != 1:
            raise ValueError("a flow needs exactly one trigger node")

        used_ports = set()
        for edge in self.edges:
            if edge.source not in specs or edge.target not in specs:
                raise ValueError(f"edge {edge.id!r} points to a missing node")
            if edge.source_port not in ports[edge.source]:
                raise ValueError(f"edge {edge.id!r} uses unknown port {edge.source_port!r}")
            if specs[edge.target].kind == "trigger":
                raise ValueError("nothing can connect into the trigger")
            if (edge.source, edge.source_port) in used_ports:
                raise ValueError(f"port {edge.source_port!r} of {edge.source!r} is already connected")
            used_ports.add((edge.source, edge.source_port))
        return self

    def problems(self, channel: str = WHATSAPP) -> list[dict]:
        """What still blocks this flow from going live; empty means ready."""
        out = []

        def add(node: FlowNode, message: str) -> None:
            out.append({"node_id": node.id, "message": f"{NODE_CATALOG[node.type].label}: {message}", "text": message[:1].upper() + message[1:]})

        for node in self.nodes:
            spec = NODE_CATALOG[node.type]
            if channel not in spec.channels:
                add(node, f"this step can't be used on {CHANNEL_LABEL[channel]}")
                continue
            for message in spec.properties.model_validate(node.properties).problems():
                # "text" is for the step's own card; "message" names the step for lists.
                out.append({"node_id": node.id, "message": f"{spec.label}: {message}", "text": message[:1].upper() + message[1:]})
        saved = self.saved_answers()
        for node in self.nodes:
            for name in sorted(saved_names_used(node.properties) - saved):
                message = f"no step saves an answer as “{name}”, so {{{{vars.{name}}}}} would always be empty"
                out.append({"node_id": node.id, "message": f"{NODE_CATALOG[node.type].label}: {message}",
                            "text": message[:1].upper() + message[1:]})
        trigger = next(n for n in self.nodes if NODE_CATALOG[n.type].kind == "trigger")
        if not any(edge.source == trigger.id for edge in self.edges):
            out.append({"node_id": trigger.id, "message": "Connect the trigger to a step", "text": "Connect the trigger to a step"})
        if channel == INSTAGRAM:
            if trigger.type == "keyword_trigger" and trigger.properties.get("match_mode") == "regex":
                add(trigger, "patterns (Regex) can't be used on Instagram; choose another way to match")
            for node, message in self._comment_problems(trigger):
                add(node, message)
        return out

    def _comment_problems(self, trigger: FlowNode) -> list[tuple[FlowNode, str]]:
        """A comment allows one DM, and nothing after it until the person answers. Follows every path
        from the trigger, knowing whether that DM was sent and answered by then."""
        nodes = {n.id: n for n in self.nodes}
        if trigger.type != "ig_comment_trigger":
            return [(n, "this step only works in a flow that starts with a comment") for n in self.nodes
                    if NODE_CATALOG[n.type].group == "comments"]
        out: dict[str, str] = {}
        todo, seen = [(trigger.id, False, False)], set()
        while todo:
            state = todo.pop()
            if state in seen:
                continue
            seen.add(state)
            node_id, sent, answered = state
            node = nodes[node_id]
            if node.type == "ig_private_reply" and sent:
                out[node_id] = "Instagram allows one DM per comment, and this path already sent it"
            elif NODE_CATALOG[node.type].window == "session" and not answered:
                out[node_id] = "Instagram only allows this once they answer your DM: connect it after “DM the commenter”, on its “They replied” path"
            for edge in (e for e in self.edges if e.source == node_id):
                mine = node.type == "ig_private_reply"
                todo.append((edge.target, sent or mine, answered or (mine and edge.source_port == "answered")))
        return [(nodes[node_id], message) for node_id, message in out.items()]

    def saved_answers(self) -> set[str]:
        """Names steps in this flow save their answers under ({{vars.<name>}})."""
        return {n.properties["save_as"] for n in self.nodes if n.properties.get("save_as") and (
            n.properties.get("wait_for_reply") and "timeout" in NODE_CATALOG[n.type].ports(n.properties) or n.properties.get("code_source") == "generate")}


class FlowWorkflowCreate(SQLModel):
    name: str = Field(min_length=1, max_length=120)
    channel: FlowChannel = WHATSAPP
    account_id: Optional[Id] = None
    graph: FlowGraph


class FlowWorkflowUpdate(SQLModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    status: Optional[FlowStatus] = None
    # Null means every account, so whether it was sent matters.
    account_id: Optional[Id] = None
    graph: Optional[FlowGraph] = None
