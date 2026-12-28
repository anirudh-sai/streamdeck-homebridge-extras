// The air freshener helper app (tools/airfreshener-helper), on this Mac only.
const HELPER = "http://127.0.0.1:8766";

/** One spray: { sent, text }. sent: the command went out, acknowledged or not. */
export const spray = () => send("spray");

/** Tells the freshener a new refill is in (no spray): { sent, text }. */
export const resetRefill = () => send("refill");

async function send(command) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 25000);
    try {
        const response = await fetch(`${HELPER}/${command}`, {
            method: "POST",
            headers: { "X-Air-Freshener": "1" },
            signal: controller.signal,
        });
        if (response.status === 404) return { sent: false, text: "Update the helper app" };
        const body = await response.json();
        const text = body.result || body.error || `error ${response.status}`;
        return { sent: response.ok || text.startsWith("sent"), text };
    } catch (e) {
        // No answer in time: it may have gone out, so it counts as sent.
        if (e && e.name === "AbortError") return { sent: true, text: "sent?, no answer from the helper app" };
        return { sent: false, text: "helper app not running" };
    } finally {
        clearTimeout(timer);
    }
}

/**
 * Battery and built-in timer: { batteryMv, timerMin, readAt }, or null (not known). They are as the
 * helper last read them; read: have it read them from the freshener now (no spray).
 */
export async function deviceInfo(read) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 25000);
    try {
        const signal = controller.signal;
        if (read) await fetch(`${HELPER}/check`, { method: "POST", headers: { "X-Air-Freshener": "1" }, signal });
        const { device } = await (await fetch(`${HELPER}/status`, { signal, cache: "no-store" })).json();
        return device && device.batteryMv > 0 ? device : null;
    } catch (e) {
        return null;
    } finally {
        clearTimeout(timer);
    }
}
