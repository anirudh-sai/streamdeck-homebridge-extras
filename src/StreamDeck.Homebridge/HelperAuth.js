// Requests to the helper on the Homebridge Mac, with its optional Basic auth login.
// The plugin carries the login inside the helper base URL (http://user:pass@host:8765,
// built by Domain.helperBase). Browsers refuse to fetch a URL with a login in it, so it is
// taken out here and sent as an Authorization header instead.

function base64(text) {
    const bytes = new TextEncoder().encode(text);
    let binary = "";
    for (const b of bytes) binary += String.fromCharCode(b);
    return btoa(binary);
}

/** fetch() for a helper URL that may carry a login. */
export function helperFetch(url, options = {}) {
    let target = url;
    const headers = new Headers(options.headers || {});
    try {
        const parsed = new URL(url);
        if (parsed.username || parsed.password) {
            const user = decodeURIComponent(parsed.username);
            const password = decodeURIComponent(parsed.password);
            headers.set("Authorization", "Basic " + base64(`${user}:${password}`));
            parsed.username = "";
            parsed.password = "";
            target = parsed.toString();
        }
    } catch (e) {
        // Not a full URL: send it as it is, and let fetch report the problem.
    }
    return fetch(target, { ...options, headers });
}
