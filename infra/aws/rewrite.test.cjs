const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { runInNewContext } = require('node:vm');
const { test } = require('node:test');

const source = readFileSync(`${__dirname}/rewrite.js`, 'utf8');

function route(uri, querystring = {}) {
    return runInNewContext(`${source}\nhandler(event)`, {
        event: { request: { uri, querystring } },
    });
}

for (const [input, expected] of [
    ['/', '/index.html'],
    ['/about', '/about.html'],
    ['/article', '/article.html'],
    ['/tags', '/tags/index.html'],
    ['/tags/go', '/tags/go.html'],
    ['/hello%20world', '/hello%20world.html'],
    ['/folder.with.dot/article', '/folder.with.dot/article.html'],
    ['/article.html', '/article.html'],
    ['/content/stylesheets/tailwind.css', '/content/stylesheets/tailwind.css'],
    ['/content/images/missing', '/content/images/missing'],
    ['/content/articles/test/clip.MOV', '/content/articles/test/clip.MOV'],
    ['/wp-content/uploads/document.pdf', '/wp-content/uploads/document.pdf'],
]) {
    test(`${input} maps to ${expected}`, () => assert.equal(route(input).uri, expected));
}

test('trailing slash redirect preserves repeated, encoded query values', () => {
    const response = route('/tags/', {
        q: { value: 'go%20lang' },
        tag: { multiValue: [{ value: 'one' }, { value: 'two' }] },
    });
    assert.equal(response.statusCode, 301);
    assert.equal(response.headers.location.value, '/tags?q=go%20lang&tag=one&tag=two');
    assert.equal(route('/article/').headers.location.value, '/article');
});

test('rewriting preserves query parameters', () => {
    const response = route('/about', { q: { value: 'one' } });
    assert.equal(response.querystring.q.value, 'one');
});

test('rejects unsafe paths without open redirects', () => {
    for (const uri of ['//example.com/', '/\\example.com/', '/hello\r\nworld/']) {
        assert.equal(route(uri).statusCode, 400);
    }
});
