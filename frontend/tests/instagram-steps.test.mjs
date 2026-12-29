import assert from 'node:assert/strict';
import { test } from 'node:test';
import { bytes, lockedChannel, nodeChannel, ownPortLabel, ownSummary, startsWhen, switchedTrigger, waitingPorts } from '../src/routes/dashboard/automation/-instagram-steps.ts';

const node = (type, properties) => ({ id: 'n', type, position: { x: 0, y: 0 }, properties });
const buttons = (...types) => types.map((type, i) => ({ key: `k${i}`, type, title: `Button ${i}`, url: '' }));

test('a step has a path per answer only while it waits for one', () => {
  const quick = { wait_for_reply: true, replies: [{ key: 'a', title: 'Yes' }, { key: 'b', title: '' }] };
  assert.deepEqual(waitingPorts(node('ig_quick_replies', quick)), ['a', 'b', 'other', 'timeout', 'error']);
  assert.deepEqual(waitingPorts(node('ig_quick_replies', { ...quick, wait_for_reply: false })), ['out', 'error']);
  // Links give nothing to wait for.
  assert.deepEqual(waitingPorts(node('ig_buttons', { wait_for_reply: true, buttons: buttons('link') })), ['out', 'error']);
  assert.deepEqual(waitingPorts(node('ig_cards', { wait_for_reply: true, cards: [{ buttons: buttons('link', 'reply') }, { buttons: [] }] })), ['k1', 'other', 'timeout', 'error']);
  assert.deepEqual(waitingPorts(node('ig_private_reply', { wait_for_reply: true })), ['answered', 'timeout', 'error']);
  assert.deepEqual(waitingPorts(node('ig_private_reply', { wait_for_reply: false })), ['out', 'error']);
  assert.equal(ownPortLabel(node('ig_quick_replies', quick), 'a'), 'Yes');
  assert.equal(ownPortLabel(node('ig_quick_replies', quick), 'b'), 'Reply 2');
  assert.equal(ownPortLabel(node('ig_quick_replies', quick), 'timeout'), null);
});

test('changing the trigger keeps the keywords both kinds have', () => {
  const catalog = { ig_comment_trigger: { defaults: { match: 'any', keywords: [], where: 'all' } } };
  const next = switchedTrigger(node('keyword_trigger', { keywords: ['price'], look_in: ['text'] }), 'ig_comment_trigger', catalog);
  assert.deepEqual([next.id, next.type, next.properties], ['n', 'ig_comment_trigger', { match: 'keywords', keywords: ['price'], where: 'all' }]);
});

test('nodeChannel and lockedChannel identify WhatsApp, Instagram, and neutral steps', () => {
  const catalog = {
    keyword_trigger: { channels: ['whatsapp', 'instagram'] },
    ig_comment_trigger: { channels: ['instagram'] },
    send_text: { channels: ['whatsapp'] },
    condition: { channels: ['whatsapp', 'instagram'] },
  };
  assert.equal(nodeChannel(catalog.keyword_trigger), 'neutral');
  assert.equal(nodeChannel(catalog.ig_comment_trigger), 'instagram');
  assert.equal(nodeChannel(catalog.send_text), 'whatsapp');
  assert.equal(lockedChannel({ nodes: [node('keyword_trigger', {}), node('condition', {})], edges: [] }, catalog), null);
  assert.equal(lockedChannel({ nodes: [node('ig_comment_trigger', {})], edges: [] }, catalog), 'instagram');
  assert.equal(lockedChannel({ nodes: [node('keyword_trigger', {}), node('send_text', {})], edges: [] }, catalog), 'whatsapp');
});

test('cards and lists say what a step does', () => {
  const comments = node('ig_comment_trigger', { match: 'keywords', keywords: ['price'], where: 'chosen', posts: [{ id: '1' }], include_replies: false });
  assert.deepEqual(startsWhen({ nodes: [comments], edges: [] }), { text: 'Comments on 1 post', keywords: ['price'] });
  assert.deepEqual(startsWhen({ nodes: [node('keyword_trigger', { keywords: ['hi'] })], edges: [] }), { text: '', keywords: ['hi'] });
  const rule = ownSummary(node('condition', { match: 'any', rules: [{ left: '{{vars.size}}', op: 'is', right: 'L' }, { left: '{{contact.name}}', op: 'empty', right: '' }] }), {}, () => undefined);
  assert.equal(rule.bubble, 'size is “L”\nor Their name is empty');
  assert.equal(bytes('नमस्ते'), 18);
});
