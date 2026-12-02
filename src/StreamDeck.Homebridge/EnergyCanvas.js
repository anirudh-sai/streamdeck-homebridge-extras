// Energy meter: fetches a plug's readings from the helper and draws the dial strip
// (200 x 100) and key (144 x 144). Values filled in with P = V x I are marked "≈".

import { helperFetch } from "./HelperAuth.js";

const FONT = "-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif";
const GREY = "#9e9e9e";
const ACCENT = "#ffd54f";
const COMPUTED = "#b0bec5";
const DIM = "#6b6b6b";
const ALERT = "#ff5252";

/**
 * Readings of one plug from the helper's /power. query: "device=<id>" (a plug the helper
 * reads itself) or "bridge=<ip:port>&aid=<n>" (a Homebridge accessory).
 * Resolves to { name, watts, volts, amps, kwh } (missing ones null), or { error }.
 */
export async function fetchPower(helperUrl, query) {
    if (!helperUrl) return { error: "Set the helper URL" };
    const base = helperUrl.replace(/\/+$/, "");
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 6000);
    try {
        const url = `${base}/power?${query}`;
        const response = await helperFetch(url, { signal: controller.signal, cache: "no-store" });
        if (response.status === 401) return { error: "Helper login wrong" };
        if (response.status === 404) return { error: "Helper too old: update it" };
        if (!response.ok) return { error: (await response.text()) || `Helper error ${response.status}` };
        return await response.json();
    } catch (e) {
        return { error: "Helper offline" };
    } finally {
        clearTimeout(timer);
    }
}

/**
 * The plugs the helper can read, for the settings page: { devices: [{ id, name, kind, model }] }
 * or { error }. rescan: make the helper look for plugs again first (takes up to a minute).
 */
export async function fetchPowerDevices(helperUrl, rescan) {
    if (!helperUrl) return { error: "Set the helper URL first" };
    const base = helperUrl.replace(/\/+$/, "");
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 120000);
    try {
        const url = `${base}/power/devices${rescan ? "?rescan=1" : ""}`;
        const response = await helperFetch(url, { signal: controller.signal, cache: "no-store" });
        if (response.status === 401) return { error: "Helper login wrong" };
        if (response.status === 404) return { error: "Helper too old: update it" };
        if (!response.ok) return { error: `Helper error ${response.status}` };
        return await response.json();
    } catch (e) {
        return { error: "Helper offline" };
    } finally {
        clearTimeout(timer);
    }
}

/** Changes whenever the drawing would change. */
export function signature(model) {
    return JSON.stringify(model);
}

function newCanvas(width, height) {
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    return [canvas, canvas.getContext("2d")];
}

function legibleText(ctx, text, x, y, font, color) {
    ctx.font = font;
    ctx.lineJoin = "round";
    ctx.save();
    ctx.shadowColor = "rgba(0,0,0,0.55)";
    ctx.shadowBlur = 3;
    ctx.lineWidth = 2;
    ctx.strokeStyle = "rgba(0,0,0,0.35)";
    ctx.strokeText(text, x, y);
    ctx.restore();
    ctx.fillStyle = color;
    ctx.fillText(text, x, y);
}

function ellipsis(ctx, text, maxWidth) {
    if (ctx.measureText(text).width <= maxWidth) return text;
    let t = text;
    while (t.length > 1 && ctx.measureText(t + "…").width > maxWidth) t = t.slice(0, -1);
    return t + "…";
}

function fittedText(ctx, text, x, y, weight, max, min, maxWidth, color) {
    let size = max;
    for (; size > min; size--) {
        ctx.font = `${weight} ${size}px ${FONT}`;
        if (ctx.measureText(text).width <= maxWidth) break;
    }
    const font = `${weight} ${size}px ${FONT}`;
    ctx.font = font;
    legibleText(ctx, ellipsis(ctx, text, maxWidth), x, y, font, color);
    ctx.font = font;
    return Math.min(ctx.measureText(text).width, maxWidth);
}

/** Lightning bolt at (x, y), size s. */
function bolt(ctx, x, y, s, color) {
    ctx.save();
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.moveTo(x + s * 0.55, y);
    ctx.lineTo(x + s * 0.1, y + s * 0.58);
    ctx.lineTo(x + s * 0.45, y + s * 0.58);
    ctx.lineTo(x + s * 0.3, y + s);
    ctx.lineTo(x + s * 0.85, y + s * 0.38);
    ctx.lineTo(x + s * 0.5, y + s * 0.38);
    ctx.closePath();
    ctx.fill();
    ctx.restore();
}

/** "≈ 1234" for a computed value. */
function shown(r) {
    return r.computed ? `≈${r.text}` : r.text;
}

/** Value (large) with its unit after it, at x (left) or ending at x (right). Returns the width. */
function valueWithUnit(ctx, r, x, y, size, maxWidth, align) {
    const valueFont = `bold ${size}px ${FONT}`;
    const unitFont = `600 ${Math.round(size * 0.5)}px ${FONT}`;
    ctx.font = valueFont;
    let vw = ctx.measureText(shown(r)).width;
    ctx.font = unitFont;
    const uw = ctx.measureText(r.unit).width;
    let scale = Math.min(1, maxWidth / (vw + 3 + uw));
    const vSize = Math.max(12, Math.floor(size * scale));
    const vFont = `bold ${vSize}px ${FONT}`;
    const uFont = `600 ${Math.max(9, Math.round(vSize * 0.5))}px ${FONT}`;
    ctx.font = vFont;
    vw = ctx.measureText(shown(r)).width;
    ctx.font = uFont;
    const uw2 = ctx.measureText(r.unit).width;
    const total = vw + 3 + uw2;
    const left = align === "right" ? x - total : align === "center" ? x - total / 2 : x;
    ctx.textAlign = "left";
    // Plug off: values greyed out, except power still flowing, which is red.
    const color = r.alert ? ALERT : r.dim ? DIM : r.computed ? COMPUTED : "#ffffff";
    legibleText(ctx, shown(r), left, y, vFont, color);
    legibleText(ctx, r.unit, left + vw + 3, y, uFont, r.alert ? ALERT : r.dim ? DIM : GREY);
    return total;
}

/**
 * model: { title, readings: [{ key, text, unit, computed, dim, alert }], message, off, note }
 * The first reading is the large one; the rest are listed beside it. off: the plug is
 * switched off (an OFF badge; the plugin marks readings dim, or alert if power still flows).
 */

/** "OFF" pill whose right edge is at x. Returns its width. */
function offBadge(ctx, x, y, size, alert) {
    ctx.save();
    ctx.font = `bold ${size}px ${FONT}`;
    const w = ctx.measureText("OFF").width + size;
    const h = size + 6;
    ctx.fillStyle = alert ? "rgba(255,82,82,0.25)" : "rgba(158,158,158,0.25)";
    const r = h / 2;
    const top = y - h + 3;
    ctx.beginPath();
    ctx.arc(x - w + r, top + r, r, Math.PI / 2, (3 * Math.PI) / 2);
    ctx.arc(x - r, top + r, r, (3 * Math.PI) / 2, Math.PI / 2);
    ctx.closePath();
    ctx.fill();
    ctx.fillStyle = alert ? ALERT : "#bdbdbd";
    ctx.textAlign = "center";
    ctx.fillText("OFF", x - w / 2, y - 1);
    ctx.restore();
    return w;
}

export function renderDial(model) {
    const [canvas, ctx] = newCanvas(200, 100);
    const alert = model.readings.some((r) => r.alert);
    bolt(ctx, 6, 6, 15, model.off ? (alert ? ALERT : DIM) : ACCENT);
    const badge = model.off ? offBadge(ctx, 194, 19, 10, alert) + 6 : 0;
    ctx.textAlign = "left";
    ctx.font = `500 10px ${FONT}`;
    const noteWidth = !model.off && model.note ? ctx.measureText(model.note).width + 8 : 0;
    fittedText(ctx, model.title, 24, 19, "500", 12, 10, 168 - badge - noteWidth, "#d0d0d0");

    if (model.message) {
        fittedText(ctx, model.message, 8, 62, "bold", 18, 11, 184, GREY);
        return canvas.toDataURL("image/png");
    }

    const [first, ...rest] = model.readings;
    if (!first) return canvas.toDataURL("image/png");

    if (rest.length === 0) {
        valueWithUnit(ctx, first, 100, 74, 40, 184, "center");
    } else {
        valueWithUnit(ctx, first, 8, 72, 36, 108, "left");
        const ys = rest.length === 1 ? [72] : rest.length === 2 ? [52, 80] : [44, 66, 88];
        rest.slice(0, 3).forEach((r, i) => valueWithUnit(ctx, r, 194, ys[i], 18, 76, "right"));
    }
    if (!model.off && model.note) {
        // Energy Total: how many plugs the sum covers.
        ctx.textAlign = "right";
        legibleText(ctx, model.note, 194, 19, `500 10px ${FONT}`, GREY);
        ctx.textAlign = "left";
    } else if (!model.off && model.readings.some((r) => r.computed)) {
        ctx.textAlign = "right";
        legibleText(ctx, "≈ calculated", 194, 19, `500 10px ${FONT}`, COMPUTED);
        ctx.textAlign = "left";
    }
    return canvas.toDataURL("image/png");
}

export function renderKey(model) {
    const [canvas, ctx] = newCanvas(144, 144);
    const alert = model.readings.some((r) => r.alert);
    bolt(ctx, 10, 10, 20, model.off ? (alert ? ALERT : DIM) : ACCENT);
    const badge = model.off ? offBadge(ctx, 138, 27, 12, alert) + 4 : 0;
    ctx.textAlign = "left";
    // Energy Total with plugs missing: "3/4" after the title.
    const partial = model.note && / of /.test(model.note) ? `  ${model.note.replace(/ of /, "/").replace(/ plugs$/, "")}` : "";
    fittedText(ctx, model.title + partial, 34, 27, "600", 16, 10, 104 - badge, "#d0d0d0");

    if (model.message) {
        ctx.textAlign = "center";
        fittedText(ctx, model.message, 72, 84, "bold", 18, 10, 128, GREY);
        return canvas.toDataURL("image/png");
    }

    const [first, ...rest] = model.readings;
    if (!first) return canvas.toDataURL("image/png");
    valueWithUnit(ctx, first, 72, rest.length ? 78 : 92, 40, 128, "center");

    // The rest, two per line.
    const lines = [];
    for (let i = 0; i < rest.length; i += 2) lines.push(rest.slice(i, i + 2));
    lines.slice(0, 2).forEach((pair, i) => {
        const y = 108 + i * 24;
        if (pair.length === 1) valueWithUnit(ctx, pair[0], 72, y, 18, 124, "center");
        else {
            valueWithUnit(ctx, pair[0], 70, y, 18, 62, "right");
            valueWithUnit(ctx, pair[1], 76, y, 18, 62, "left");
        }
    });
    return canvas.toDataURL("image/png");
}
