// Table light: a Tapo light strip the helper sets to a saved look per scene (see the helper's
// /lights). The plugin applies a scene's look when that scene is set; the settings page saves
// the strip's current look for a scene.

import { helperFetch } from "./HelperAuth.js";

function base(helperUrl) {
    return (helperUrl || "").replace(/\/+$/, "");
}

async function call(url, options, ms) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), ms);
    try {
        return await helperFetch(url, { ...options, signal: controller.signal, cache: "no-store" });
    } finally {
        clearTimeout(timer);
    }
}

/** { lights: [{ id, name, model }], looks: { id: [look, ...] } } or { error }. */
export async function fetchLights(helperUrl) {
    if (!helperUrl) return { error: "Set the helper URL first" };
    try {
        const response = await call(`${base(helperUrl)}/lights`, {}, 120000);
        if (response.status === 401) return { error: "Helper login wrong" };
        if (response.status === 404) return { error: "Helper too old: update it" };
        if (!response.ok) return { error: `Helper error ${response.status}` };
        return await response.json();
    } catch (e) {
        return { error: "Helper offline" };
    }
}

/** Saves the light's current look as <look>: "" when done, else why not. */
export async function learnLook(helperUrl, light, look) {
    try {
        const q = `light=${encodeURIComponent(light)}&look=${encodeURIComponent(look)}`;
        const response = await call(`${base(helperUrl)}/lights/learn?${q}`, { method: "POST" }, 15000);
        if (response.ok) return "";
        if (response.status === 401) return "Helper login wrong";
        return (await response.text()) || `Helper error ${response.status}`;
    } catch (e) {
        return "Helper offline";
    }
}

/** Sets a saved look: "set", "off" (the light is off), "none" (no look saved) or an error. */
export async function applyLook(helperUrl, light, look) {
    try {
        const q = `light=${encodeURIComponent(light)}&look=${encodeURIComponent(look)}`;
        const response = await call(`${base(helperUrl)}/lights/apply?${q}`, { method: "POST" }, 15000);
        if (response.status === 204) return "set";
        if (response.status === 409) return "off";
        if (response.status === 404) return "none";
        return (await response.text()) || `Helper error ${response.status}`;
    } catch (e) {
        return "Helper offline";
    }
}

/** Sends the table light setup (JSON text) for the helper to run by itself: "" or an error. */
export async function postAuto(helperUrl, setup) {
    try {
        const response = await call(`${base(helperUrl)}/lights/auto`, { method: "POST", body: setup, headers: { "Content-Type": "text/plain" } }, 15000);
        if (response.ok) return "";
        if (response.status === 404) return "Helper too old: update it";
        return (await response.text()) || `Helper error ${response.status}`;
    } catch (e) {
        return "Helper offline";
    }
}
