from pydantic import BaseModel, Field


class ConnectCatalog(BaseModel):
    catalog_id: str = Field(pattern=r"^\d{5,30}$")
