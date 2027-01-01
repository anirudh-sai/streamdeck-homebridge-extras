// What Claude Code is doing on the Mac with the helper (GET /claude on the Now Playing helper).
import { helperFetch } from "./HelperAuth.js";

/**
 * { sessions: [{ id, project, state, since }], usage, now } (state: working, waiting, idle),
 * or { error }.
 */
export async function fetchClaude(helperUrl) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 8000);
    try {
        const response = await helperFetch(`${helperUrl.replace(/\/+$/, "")}/claude`, {
            signal: controller.signal,
            cache: "no-store",
        });
        if (response.status === 404) return { error: "Update the helper" };
        if (!response.ok) return { error: `Helper error ${response.status}` };
        return await response.json();
    } catch (e) {
        return { error: "Helper offline" };
    } finally {
        clearTimeout(timer);
    }
}
