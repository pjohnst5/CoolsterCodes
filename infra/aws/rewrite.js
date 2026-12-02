function handler(event) {
    var request = event.request;
    var uri = request.uri;

    // Reject ambiguous paths rather than creating a protocol-relative redirect.
    if (uri.indexOf('//') !== -1 || /[\u0000-\u0020\\]/.test(uri)) {
        return { statusCode: 400, statusDescription: 'Bad Request' };
    }

    var canonicalHost = '${CustomDomainName}';
    var host = request.headers && request.headers.host;
    var redirectHost = canonicalHost && host && host.value.toLowerCase() === 'www.' + canonicalHost;
    var mediaPath = uri.indexOf('/content/') === 0 || uri.indexOf('/wp-content/') === 0;
    var removeSlash = !mediaPath && uri.length > 1 && uri.endsWith('/');
    if (redirectHost || removeSlash) {
        var target = removeSlash ? uri.slice(0, -1) : uri;
        if (redirectHost) {
            target = 'https://' + canonicalHost + target;
        }
        var pairs = [];
        var query = request.querystring || {};
        Object.keys(query).forEach(function (key) {
            var item = query[key];
            var values = item.multiValue || [item];
            values.forEach(function (value) {
                pairs.push(key + '=' + value.value);
            });
        });
        if (pairs.length) {
            target += '?' + pairs.join('&');
        }
        return {
            statusCode: 301,
            statusDescription: 'Moved Permanently',
            headers: { location: { value: target } }
        };
    }

    if (mediaPath) {
        return request;
    }

    if (uri === '/') {
        request.uri = '/index.html';
    } else if (uri === '/tags') {
        request.uri = '/tags/index.html';
    } else if (uri.slice(uri.lastIndexOf('/') + 1).indexOf('.') === -1) {
        request.uri += '.html';
    }
    return request;
}
