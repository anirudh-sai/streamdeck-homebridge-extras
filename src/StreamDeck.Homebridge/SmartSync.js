// Smart Panels on several Stream Decks: the helper keeps one shared state (layout, the lone
// panel's flash, the slots remembered, event times), so they all show the same panels.

import { helperFetch } from "./HelperAuth.js";

/** Sends this Stream Deck's state; the shared state back, or null (helper offline or too old). */
export async function smartSync(helperUrl, state) {
    if (!helperUrl) return null;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 4000);
    try {
        const response = await helperFetch(`${helperUrl.replace(/\/+$/, "")}/smart/sync`, {
            method: "POST",
            headers: { "Content-Type": "text/plain" },
            body: JSON.stringify(state),
            signal: controller.signal,
            cache: "no-store",
        });
        if (!response.ok) return null;
        return await response.json();
    } catch (e) {
        return null;
    } finally {
        clearTimeout(timer);
    }
}
