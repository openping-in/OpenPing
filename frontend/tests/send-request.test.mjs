import assert from 'node:assert/strict';
import { test } from 'node:test';
import { blanks, exampleValues, getRequest, postRequest, sendBody, withPlaceholders } from '../src/lib/send-request.ts';

const header = { format: null, tokens: [], media: false, sample: false, location: false };
const visit = { header, body: { tokens: ['1', '2'] }, buttons: [{ index: 0, label: 'Track' }] };

test('the examples a template was approved with fill its blanks', () => {
  assert.deepEqual(exampleValues(visit, { body: { examples: [['Priya', 'Saturday']] } }), { 'body.1': 'Priya', 'body.2': 'Saturday' });
  assert.deepEqual(exampleValues(visit, null), {});
});

test('a document needs a link; a picture has its own', () => {
  const media = (format) => blanks({ ...visit, header: { ...header, format, media: true, sample: true } })[0];
  assert.equal(media('DOCUMENT').optional, undefined);
  assert.equal(media('IMAGE').optional, true);
});

test('empty needed values get a placeholder, optional ones are left out', () => {
  const v = { ...visit, header: { ...header, format: 'IMAGE', media: true, sample: true } };
  assert.deepEqual(withPlaceholders(v, { 'body.1': 'Priya' }), { 'body.1': 'Priya', 'body.2': 'your value', 'buttons.0': 'your value' });
});

test('POST and GET carry the same message', () => {
  const filled = { 'body.1': "O'Brien & co", 'body.2': '', 'buttons.0': 'a/1' };
  const body = sendBody('+911234000001', 't1', filled);
  assert.deepEqual(body, { to: '+911234000001', template_id: 't1', variables: { body: { 1: "O'Brien & co" }, buttons: { 0: 'a/1' } } });
  const url = new URL(getRequest('https://a.test/api', 'tok', '+911234000001', 't1', filled));
  assert.deepEqual(Object.fromEntries(url.searchParams), { token: 'tok', to: '+911234000001', template_id: 't1', 'body.1': "O'Brien & co", 'buttons.0': 'a/1' });
  const curl = postRequest('https://a.test/api', 'tok', '+911234000001', 't1', filled);
  assert.deepEqual(JSON.parse(curl.split("-d '")[1].slice(0, -1).replaceAll("'\\''", "'")), body);
});
