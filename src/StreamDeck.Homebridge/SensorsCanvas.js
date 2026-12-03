// Sensors: fetches the helper's /sensors (Tapo hub temperature / humidity and door sensors)
// and draws the dial strip (200 x 100) and key (144 x 144).

import { helperFetch } from "./HelperAuth.js";

const FONT = "-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif";
const GREY = "#9e9e9e";
const DIM = "#6b6b6b";
const ALERT = "#ff5252";
const WARM = "#ffb74d";
const HUMID = "#4fc3f7";

/**
 * The sensors the helper reads: { sensors: [{ id, name, kind, temp, unit, humidity, open,
 * online, lowBattery }] } or { error }. fresh: read the hub now, not from its short cache.
 */
export async function fetchSensors(helperUrl, fresh) {
    if (!helperUrl) return { error: "Set the helper URL" };
    const base = helperUrl.replace(/\/+$/, "");
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 15000);
    try {
        const response = await helperFetch(`${base}/sensors${fresh ? "?fresh=1" : ""}`, {
            signal: controller.signal,
            cache: "no-store",
        });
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

/** Text shrunk from max to min to fit maxWidth, then cut with "…". Returns its width. */
function fittedText(ctx, text, x, y, weight, max, min, maxWidth, color) {
    let size = max;
    for (; size > min; size--) {
        ctx.font = `${weight} ${size}px ${FONT}`;
        if (ctx.measureText(text).width <= maxWidth) break;
    }
    const font = `${weight} ${size}px ${FONT}`;
    ctx.font = font;
    const shown = ellipsis(ctx, text, maxWidth);
    legibleText(ctx, shown, x, y, font, color);
    ctx.font = font;
    return ctx.measureText(shown).width;
}

/** Door (frame, leaf, handle), open: the leaf swung aside. Size s, top left (x, y). */
function doorIcon(ctx, x, y, s, color, open) {
    ctx.save();
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = Math.max(1.5, s / 10);
    ctx.lineJoin = "round";
    ctx.strokeRect(x + s * 0.18, y + s * 0.04, s * 0.64, s * 0.92);
    if (open) {
        ctx.beginPath();
        ctx.moveTo(x + s * 0.18, y + s * 0.04);
        ctx.lineTo(x + s * 0.5, y + s * 0.16);
        ctx.lineTo(x + s * 0.5, y + s * 0.84);
        ctx.lineTo(x + s * 0.18, y + s * 0.96);
        ctx.closePath();
        ctx.globalAlpha = 0.45;
        ctx.fill();
    } else {
        ctx.beginPath();
        ctx.arc(x + s * 0.66, y + s * 0.52, s * 0.05, 0, Math.PI * 2);
        ctx.fill();
    }
    ctx.restore();
}

/** Thermometer, size s, top left (x, y). */
function thermometer(ctx, x, y, s, color) {
    ctx.save();
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = Math.max(1.5, s / 9);
    ctx.lineCap = "round";
    const cx = x + s * 0.5;
    ctx.beginPath();
    ctx.moveTo(cx - s * 0.14, y + s * 0.62);
    ctx.lineTo(cx - s * 0.14, y + s * 0.14);
    ctx.arc(cx, y + s * 0.14, s * 0.14, Math.PI, 0);
    ctx.lineTo(cx + s * 0.14, y + s * 0.62);
    ctx.stroke();
    ctx.beginPath();
    ctx.arc(cx, y + s * 0.78, s * 0.2, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
}

/** Page dots, right edge at x. */
function pageDots(ctx, model, x, y) {
    if (!(model.pages > 1)) return;
    for (let i = 0; i < model.pages; i++) {
        ctx.beginPath();
        ctx.arc(x - (model.pages - 1 - i) * 9, y, 2.5, 0, Math.PI * 2);
        ctx.fillStyle = i === model.page ? "#ffffff" : "rgba(255,255,255,0.3)";
        ctx.fill();
    }
}

/** The colour of a temperature text (cool to hot). */
function tempColor(row) {
    if (row.stale) return DIM;
    return row.hot ? WARM : "#ffffff";
}

/** "26.5°" large, then "68%" in blue, as a pair centred or left-aligned at x. Returns nothing. */
function pair(ctx, row, x, y, size, maxWidth, align) {
    const temp = row.stale ? "–" : row.temp;
    const humidity = row.stale || row.humidity === "" ? "" : row.humidity;
    const gap = Math.round(size * 0.4);
    let s = size;
    let tw;
    let hw;
    for (; s > 10; s--) {
        ctx.font = `bold ${s}px ${FONT}`;
        tw = ctx.measureText(temp).width;
        hw = humidity ? ctx.measureText(humidity).width : 0;
        if (tw + (humidity ? gap + hw : 0) <= maxWidth) break;
    }
    const total = tw + (humidity ? gap + hw : 0);
    const left = align === "center" ? x - total / 2 : align === "right" ? x - total : x;
    ctx.textAlign = "left";
    legibleText(ctx, temp, left, y, `bold ${s}px ${FONT}`, tempColor(row));
    if (humidity) legibleText(ctx, humidity, left + tw + gap, y, `bold ${s}px ${FONT}`, HUMID);
}

function lowBattery(ctx, x, y, size) {
    legibleText(ctx, "LOW BATT", x, y, `bold ${size}px ${FONT}`, ALERT);
}

/**
 * model: { mode: "climate" | "open" | "closed" | "message", title, message, rows, page, pages }
 * climate rows: { name, temp, humidity, stale, hot, low }; open rows: { name }.
 * "closed": only door sensors were picked and every door is shut.
 */
export function renderDial(model) {
    const [canvas, ctx] = newCanvas(200, 100);
    ctx.textAlign = "left";
    const open = model.mode === "open";
    const headColor = open ? ALERT : "#d0d0d0";
    if (open) doorIcon(ctx, 5, 5, 17, ALERT, true);
    else if (model.mode === "closed") doorIcon(ctx, 5, 5, 17, "#81c784", false);
    else thermometer(ctx, 5, 5, 17, WARM);
    const title = open ? (model.rows.length > 1 ? "DOORS OPEN" : "DOOR OPEN") : model.title;
    fittedText(ctx, title, 26, 19, open ? "bold" : "500", 12, 10, 140, headColor);
    pageDots(ctx, model, 194, 14);

    if (model.mode === "message") {
        fittedText(ctx, model.message, 8, 62, "bold", 18, 11, 184, GREY);
        return canvas.toDataURL("image/png");
    }
    if (model.mode === "closed") {
        ctx.textAlign = "center";
        fittedText(ctx, "All closed", 100, 68, "bold", 30, 14, 184, "#81c784");
        return canvas.toDataURL("image/png");
    }

    const rows = model.rows;
    if (open) {
        if (rows.length === 1) {
            ctx.textAlign = "center";
            fittedText(ctx, rows[0].name, 100, 68, "bold", 30, 13, 188, "#ffffff");
        } else {
            const ys = rows.length === 2 ? [52, 82] : [46, 68, 90];
            rows.forEach((r, i) => fittedText(ctx, r.name, 10, ys[i], "bold", rows.length === 2 ? 22 : 17, 12, 182, "#ffffff"));
        }
        return canvas.toDataURL("image/png");
    }

    if (rows.length === 1) {
        const r = rows[0];
        ctx.textAlign = "left";
        ctx.font = `500 11px ${FONT}`;
        pair(ctx, r, 100, 74, 40, 188, "center");
        ctx.textAlign = "left";
        if (r.low) lowBattery(ctx, 8, 94, 9);
        else if (r.name && r.name !== model.title) {
            ctx.textAlign = "center";
            fittedText(ctx, r.name, 100, 94, "500", 11, 9, 184, GREY);
        }
        return canvas.toDataURL("image/png");
    }

    const ys = rows.length === 2 ? [50, 84] : [44, 67, 90];
    const size = rows.length === 2 ? 26 : 19;
    rows.forEach((r, i) => {
        ctx.textAlign = "left";
        const labelWidth = rows.length === 2 ? 74 : 70;
        fittedText(ctx, r.name, 8, ys[i], "500", rows.length === 2 ? 14 : 12, 9, labelWidth, r.low ? ALERT : "#d0d0d0");
        pair(ctx, r, 194, ys[i], size, 188 - labelWidth - 6, "right");
    });
    return canvas.toDataURL("image/png");
}

export function renderKey(model) {
    const [canvas, ctx] = newCanvas(144, 144);
    ctx.textAlign = "left";
    const open = model.mode === "open";
    if (open) doorIcon(ctx, 9, 9, 22, ALERT, true);
    else if (model.mode === "closed") doorIcon(ctx, 9, 9, 22, "#81c784", false);
    else thermometer(ctx, 9, 9, 22, WARM);
    const title = open ? (model.rows.length > 1 ? "DOORS OPEN" : "DOOR OPEN") : model.title;
    fittedText(ctx, title, 38, 27, open ? "bold" : "600", 15, 10, model.pages > 1 ? 70 : 100, open ? ALERT : "#d0d0d0");
    pageDots(ctx, model, 136, 22);

    if (model.mode === "message") {
        ctx.textAlign = "center";
        fittedText(ctx, model.message, 72, 84, "bold", 18, 10, 128, GREY);
        return canvas.toDataURL("image/png");
    }
    if (model.mode === "closed") {
        ctx.textAlign = "center";
        fittedText(ctx, "All closed", 72, 88, "bold", 26, 12, 130, "#81c784");
        return canvas.toDataURL("image/png");
    }

    const rows = model.rows;
    ctx.textAlign = "center";
    if (open) {
        const ys = rows.length === 1 ? [88] : rows.length === 2 ? [74, 114] : [62, 92, 122];
        const size = rows.length === 1 ? 28 : rows.length === 2 ? 22 : 18;
        rows.forEach((r, i) => fittedText(ctx, r.name, 72, ys[i], "bold", size, 11, 132, "#ffffff"));
        return canvas.toDataURL("image/png");
    }

    if (rows.length === 1) {
        const r = rows[0];
        pair(ctx, r, 72, 92, 36, 132, "center");
        ctx.textAlign = "center";
        if (r.low) lowBattery(ctx, 72, 138, 10);
        else if (r.name && r.name !== model.title) fittedText(ctx, r.name, 72, 128, "500", 14, 9, 130, GREY);
        return canvas.toDataURL("image/png");
    }

    const ys = [74, 126];
    rows.slice(0, 2).forEach((r, i) => {
        ctx.textAlign = "center";
        fittedText(ctx, r.name, 72, ys[i] - 25, "500", 13, 9, 132, r.low ? ALERT : GREY);
        pair(ctx, r, 72, ys[i], 26, 132, "center");
    });
    return canvas.toDataURL("image/png");
}
