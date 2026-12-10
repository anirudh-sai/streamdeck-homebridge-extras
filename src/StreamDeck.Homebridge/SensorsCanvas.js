// Sensors: fetches the helper's /sensors (Tapo hub and Tuya temperature / humidity and door
// sensors) and draws the dial strip (200 x 100) and key (144 x 144).
//
// Drawn like the air purifier and AC strips: a status dot and the name on top with the state
// at the right in colour, a grey caption over a large value, coloured values on the right, a
// bar and chips at the bottom, page dots under a long list; keys are tinted tiles.

import { helperFetch } from "./HelperAuth.js";

const FONT = "-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif";
const GREY = "#9e9e9e";
const ALERT = "#ff5252";
const HUMID = "#4fc3f7";
const ACCENT = "#80deea";
const GOOD = "#66bb6a";
const OFFLINE = "#757575";
const MOTION = "#ffb300";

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

/** Text shrunk from max to min px to fit maxWidth, then cut with "…". Returns its width. */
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

function roundedPath(ctx, x, y, w, h, r) {
    ctx.beginPath();
    if (ctx.roundRect) ctx.roundRect(x, y, w, h, r);
    else ctx.rect(x, y, w, h);
}

function dot(ctx, x, y, r, color) {
    ctx.beginPath();
    ctx.arc(x, y, r + 1, 0, Math.PI * 2);
    ctx.fillStyle = "rgba(0,0,0,0.35)";
    ctx.fill();
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    ctx.fillStyle = color;
    ctx.fill();
}

/** Small rounded label (right edge at `right`), lit when `on`. Returns the next chip's right edge. */
function chip(ctx, text, right, y, on, color) {
    ctx.font = `bold 10px ${FONT}`;
    const w = ctx.measureText(text).width + 10;
    const x = right - w;
    roundedPath(ctx, x, y, w, 16, 5);
    ctx.fillStyle = on ? color : "rgba(255,255,255,0.12)";
    ctx.fill();
    ctx.fillStyle = on ? "#000000" : "#bdbdbd";
    ctx.textAlign = "left";
    ctx.fillText(text, x + 5, y + 12);
    return x - 4;
}

/** The same chip, left edge at x. Returns the next chip's left edge. */
function chipLeft(ctx, text, x, y, on, color) {
    ctx.font = `bold 10px ${FONT}`;
    const w = ctx.measureText(text).width + 10;
    chip(ctx, text, x + w, y, on, color);
    return x + w + 4;
}

function pageDots(ctx, page, count) {
    if (!(count > 1)) return;
    const x0 = 100 - (count - 1) * 4;
    for (let i = 0; i < count; i++) {
        ctx.beginPath();
        ctx.arc(x0 + i * 8, 97, 1.6, 0, Math.PI * 2);
        ctx.fillStyle = i === page ? "#ffffff" : "rgba(255,255,255,0.3)";
        ctx.fill();
    }
}

function bar(ctx, x, y, w, h, fraction, color) {
    roundedPath(ctx, x, y, w, h, h / 2);
    ctx.fillStyle = "rgba(255,255,255,0.15)";
    ctx.fill();
    if (fraction > 0) {
        roundedPath(ctx, x, y, Math.max(h, w * Math.min(1, fraction)), h, h / 2);
        ctx.fillStyle = color;
        ctx.fill();
    }
}

/** Top row: status dot, the name, and on the right the state in colour. */
function topRow(ctx, title, dotColor, right, rightColor) {
    dot(ctx, 12, 15, 4, dotColor);
    ctx.textAlign = "right";
    ctx.font = `bold 13px ${FONT}`;
    const w = right ? ctx.measureText(right).width : 0;
    if (right) legibleText(ctx, right, 194, 20, `bold 13px ${FONT}`, rightColor);
    ctx.textAlign = "left";
    fittedText(ctx, title, 22, 19, "500", 12, 10, 164 - w, "#d0d0d0");
}

/** The first sensor that is not comfortable sets the dot; else green (grey when all are offline). */
function worstColor(rows) {
    const odd = rows.find((r) => !r.stale && r.comfort !== "Comfortable");
    return odd ? odd.comfortColor : rows.every((r) => r.stale) ? OFFLINE : GOOD;
}

// Dial strip ---------------------------------------------------------------

/** One sensor: temperature large, humidity at the right with its bar, name and battery below. */
function climateOne(ctx, model, row) {
    topRow(ctx, model.title, row.comfortColor, row.comfort, row.comfortColor);
    legibleText(ctx, "Temp", 8, 38, `600 11px ${FONT}`, GREY);
    const w = fittedText(ctx, row.temp, 8, 72, "bold", 38, 24, 78, row.stale ? OFFLINE : "#ffffff");
    legibleText(ctx, row.tempUnit, 8 + w + 3, 56, `600 14px ${FONT}`, GREY);

    ctx.textAlign = "right";
    legibleText(ctx, "Humidity", 194, 38, `600 11px ${FONT}`, GREY);
    if (row.humidity) fittedText(ctx, row.humidity, 194, 72, "bold", 30, 20, 84, row.stale ? OFFLINE : HUMID);
    ctx.textAlign = "left";

    bar(ctx, 8, 78, 186, 7, row.stale ? 0 : row.humidityPct / 100, HUMID);
    fittedText(ctx, row.name, 8, 96, "500", 11, 9, row.low ? 120 : 184, GREY);
    if (row.low) chip(ctx, "LOW BATT", 194, 85, true, ALERT);
}

/** Several sensors: a row each (dot in the comfort colour, name, temperature, humidity). */
function climateMany(ctx, model) {
    const rows = model.rows;
    topRow(ctx, model.title, worstColor(rows), `${model.total} sensors`, GREY);
    const ys = rows.length === 2 ? [54, 84] : [45, 67, 89];
    const size = rows.length === 2 ? 24 : 18;
    rows.forEach((r, i) => {
        const y = ys[i];
        dot(ctx, 12, y - size * 0.35, 3.5, r.comfortColor);
        ctx.font = `bold ${size}px ${FONT}`;
        const t = r.stale ? "--" : `${r.temp}°`;
        const tw = ctx.measureText(t).width;
        const hw = r.humidity && !r.stale ? ctx.measureText(r.humidity).width + 8 : 0;
        ctx.textAlign = "left";
        fittedText(ctx, r.name, 22, y, "500", rows.length === 2 ? 14 : 12, 9, Math.max(36, 168 - tw - hw), r.low ? ALERT : "#d0d0d0");
        ctx.textAlign = "right";
        if (hw) legibleText(ctx, r.humidity, 194, y, `bold ${size}px ${FONT}`, HUMID);
        legibleText(ctx, t, 194 - hw, y, `bold ${size}px ${FONT}`, r.stale ? OFFLINE : "#ffffff");
        ctx.textAlign = "left";
    });
    pageDots(ctx, model.page, model.pages);
}

/** An open door (or several): the names in white, OPEN in red. */
function doorsOpen(ctx, model) {
    const rows = model.rows;
    topRow(ctx, model.title, ALERT, model.openCount > 1 ? `${model.openCount} open` : "Door open", ALERT);
    if (rows.length === 1) {
        legibleText(ctx, "Open door", 8, 38, `600 11px ${FONT}`, GREY);
        fittedText(ctx, rows[0].name, 8, 68, "bold", 30, 14, 184, "#ffffff");
        const next = chipLeft(ctx, "OPEN", 8, 78, true, ALERT);
        if (model.shut > 0) chipLeft(ctx, `${model.shut} shut`, next, 78, false, GOOD);
        if (rows[0].low) chip(ctx, "LOW BATT", 194, 78, true, ALERT);
    } else {
        const ys = rows.length === 2 ? [54, 84] : [46, 68, 90];
        const size = rows.length === 2 ? 22 : 17;
        rows.forEach((r, i) => {
            dot(ctx, 12, ys[i] - size * 0.32, 3.5, ALERT);
            fittedText(ctx, r.name, 22, ys[i], "bold", size, 12, 172, "#ffffff");
        });
    }
    pageDots(ctx, model.page, model.pages);
}

/** Only doors picked, all shut. */
function doorsClosed(ctx, model) {
    topRow(ctx, model.title, GOOD, "All closed", GOOD);
    legibleText(ctx, "Doors", 8, 38, `600 11px ${FONT}`, GREY);
    fittedText(ctx, "Closed", 8, 72, "bold", 38, 24, 120, GOOD);
    ctx.textAlign = "right";
    legibleText(ctx, "Sensors", 194, 38, `600 11px ${FONT}`, GREY);
    legibleText(ctx, String(model.shut), 194, 72, `bold 30px ${FONT}`, "#ffffff");
    ctx.textAlign = "left";
    if (model.low) chip(ctx, "LOW BATT", 194, 80, true, ALERT);
}

/** Motion sensors: one large, or a row each (dot, name, Motion / when last seen). */
function motionPanel(ctx, model) {
    const rows = model.rows;
    const active = model.activeCount > 0;
    const state = active ? (model.activeCount > 1 ? `${model.activeCount} motion` : "Motion") : "Clear";
    const allStale = rows.every((r) => r.stale);
    topRow(ctx, model.title, allStale ? OFFLINE : active ? MOTION : GOOD, state, active ? MOTION : GOOD);
    if (rows.length === 1) {
        const r = rows[0];
        legibleText(ctx, "Motion", 8, 38, `600 11px ${FONT}`, GREY);
        const big = r.stale ? "Offline" : r.active ? "Detected" : "Clear";
        fittedText(ctx, big, 8, 72, "bold", 34, 20, 120, r.stale ? OFFLINE : r.active ? MOTION : GOOD);
        if (r.ago && !r.stale) {
            ctx.textAlign = "right";
            legibleText(ctx, "Last", 194, 38, `600 11px ${FONT}`, GREY);
            fittedText(ctx, r.active ? "now" : r.ago, 194, 70, "bold", 20, 12, 70, "#ffffff");
            ctx.textAlign = "left";
        }
        fittedText(ctx, r.name, 8, 94, "500", 11, 9, r.low ? 120 : 184, GREY);
        if (r.low) chip(ctx, "LOW BATT", 194, 82, true, ALERT);
    } else {
        const ys = rows.length === 2 ? [54, 84] : [46, 68, 90];
        const size = rows.length === 2 ? 18 : 14;
        rows.forEach((r, i) => {
            const y = ys[i];
            const color = r.stale ? OFFLINE : r.active ? MOTION : GOOD;
            dot(ctx, 12, y - size * 0.35, 3.5, color);
            const right = r.stale ? "Offline" : r.active ? "Motion" : r.ago || "Clear";
            ctx.textAlign = "right";
            ctx.font = `bold ${size}px ${FONT}`;
            const rw = ctx.measureText(right).width;
            legibleText(ctx, right, 194, y, `bold ${size}px ${FONT}`, r.active ? MOTION : r.stale ? OFFLINE : GREY);
            ctx.textAlign = "left";
            fittedText(ctx, r.name, 22, y, "500", size, 9, Math.max(36, 164 - rw), r.low ? ALERT : "#ffffff");
        });
    }
    pageDots(ctx, model.page, model.pages);
}

/**
 * model: { mode: "climate" | "open" | "closed" | "motion" | "message", title, message, rows, total, page,
 *          pages, openCount, shut, low }
 * climate rows: { name, temp, tempUnit, humidity, humidityPct, stale, comfort, comfortColor, low };
 * open rows: { name, low }.
 */
export function renderDial(model) {
    const [canvas, ctx] = newCanvas(200, 100);
    ctx.textAlign = "left";
    if (model.mode === "message") {
        topRow(ctx, model.title || "Sensors", OFFLINE, "", GREY);
        fittedText(ctx, model.message, 8, 60, "bold", 20, 13, 184, GREY);
    } else if (model.mode === "open") doorsOpen(ctx, model);
    else if (model.mode === "closed") doorsClosed(ctx, model);
    else if (model.mode === "motion") motionPanel(ctx, model);
    else if (model.rows.length === 1) climateOne(ctx, model, model.rows[0]);
    else climateMany(ctx, model);
    return canvas.toDataURL("image/png");
}

// Keys ---------------------------------------------------------------------

/** Key background: a lit tile when the key has something to flag. */
function keyTile(ctx, lit, color) {
    roundedPath(ctx, 6, 6, 132, 132, 20);
    ctx.fillStyle = lit ? color : "rgba(255,255,255,0.06)";
    ctx.globalAlpha = lit ? 0.28 : 1;
    ctx.fill();
    ctx.globalAlpha = 1;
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

/** Motion: a dot with waves either side, lit when detecting. */
function motionIcon(ctx, cx, cy, s, color) {
    ctx.save();
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = Math.max(1.5, s / 12);
    ctx.lineCap = "round";
    ctx.beginPath();
    ctx.arc(cx, cy, s * 0.12, 0, Math.PI * 2);
    ctx.fill();
    for (const r of [0.3, 0.48]) {
        ctx.beginPath();
        ctx.arc(cx, cy, s * r, -Math.PI / 4, Math.PI / 4);
        ctx.stroke();
        ctx.beginPath();
        ctx.arc(cx, cy, s * r, (3 * Math.PI) / 4, (5 * Math.PI) / 4);
        ctx.stroke();
    }
    ctx.restore();
}

function keyDots(ctx, model) {
    if (!(model.pages > 1)) return;
    const x0 = 72 - (model.pages - 1) * 4;
    for (let i = 0; i < model.pages; i++) {
        ctx.beginPath();
        ctx.arc(x0 + i * 8, 133, 1.8, 0, Math.PI * 2);
        ctx.fillStyle = i === model.page ? "#ffffff" : "rgba(255,255,255,0.3)";
        ctx.fill();
    }
}

/** The humidity as the key's value: the room, the humidity large with its bar, or a row per
 * sensor (two at most, the rest paged). */
function humidityKey(canvas, ctx, model, rows) {
    ctx.textAlign = "center";
    if (rows.length === 1) {
        const r = rows[0];
        const stale = r.stale || !r.humidity;
        fittedText(ctx, r.name, 72, 34, "600", 17, 10, 124, r.low ? ALERT : GREY);
        fittedText(ctx, stale ? "--" : r.humidity, 72, 90, "bold", 46, 24, 124, stale ? OFFLINE : HUMID);
        bar(ctx, 24, 104, 96, 6, stale ? 0 : r.humidityPct / 100, HUMID);
        fittedText(ctx, "Humidity", 72, 128, "600", 14, 9, 124, "#cfcfcf");
        return canvas.toDataURL("image/png");
    }
    rows.slice(0, 2).forEach((r, i) => {
        const y = 48 + i * 54;
        fittedText(ctx, r.name, 72, y, "600", 13, 9, 120, r.low ? ALERT : GREY);
        const stale = r.stale || !r.humidity;
        fittedText(ctx, stale ? "--" : r.humidity, 72, y + 28, "bold", 26, 14, 120, stale ? OFFLINE : HUMID);
    });
    ctx.fillStyle = "rgba(255,255,255,0.12)";
    ctx.fillRect(24, 74, 96, 1);
    keyDots(ctx, model);
    return canvas.toDataURL("image/png");
}

export function renderKey(model) {
    const [canvas, ctx] = newCanvas(144, 144);
    ctx.textAlign = "center";

    if (model.mode === "message") {
        keyTile(ctx, false, ACCENT);
        fittedText(ctx, model.title || "Sensors", 72, 52, "600", 18, 11, 124, "#d0d0d0");
        fittedText(ctx, model.message, 72, 88, "bold", 18, 11, 124, GREY);
        return canvas.toDataURL("image/png");
    }

    if (model.mode === "open") {
        keyTile(ctx, true, ALERT);
        doorIcon(ctx, 52, 12, 40, ALERT, true);
        const rows = model.rows;
        if (rows.length === 1) {
            fittedText(ctx, rows[0].name, 72, 88, "bold", 28, 12, 124, "#ffffff");
            fittedText(ctx, "OPEN", 72, 118, "bold", 20, 12, 124, ALERT);
        } else {
            const ys = rows.length === 2 ? [88, 114] : [82, 99, 116];
            rows.forEach((r, i) => fittedText(ctx, r.name, 72, ys[i], "bold", rows.length === 2 ? 20 : 15, 10, 124, "#ffffff"));
        }
        keyDots(ctx, model);
        return canvas.toDataURL("image/png");
    }

    if (model.mode === "motion") {
        const active = model.activeCount > 0;
        keyTile(ctx, active, MOTION);
        motionIcon(ctx, 72, 34, 44, active ? MOTION : GOOD);
        const rows = model.rows;
        if (rows.length === 1) {
            const r = rows[0];
            fittedText(ctx, r.stale ? "Offline" : r.active ? "Motion" : "Clear", 72, 90, "bold", 30, 14, 124, r.stale ? OFFLINE : r.active ? MOTION : GOOD);
            fittedText(ctx, r.active || !r.ago ? r.name : `${r.name} · ${r.ago}`, 72, 118, "600", 15, 9, 124, r.low ? ALERT : "#cfcfcf");
        } else {
            fittedText(ctx, active ? `${model.activeCount} motion` : "Clear", 72, 90, "bold", 28, 14, 124, active ? MOTION : GOOD);
            const names = rows.filter((r) => r.active).map((r) => r.name).join(", ");
            fittedText(ctx, active ? names : `${model.total} sensors`, 72, 118, "600", 15, 9, 124, "#cfcfcf");
        }
        keyDots(ctx, model);
        return canvas.toDataURL("image/png");
    }

    if (model.mode === "closed") {
        keyTile(ctx, true, GOOD);
        doorIcon(ctx, 52, 12, 40, GOOD, false);
        fittedText(ctx, "Closed", 72, 88, "bold", 32, 14, 124, GOOD);
        fittedText(ctx, model.shut === 1 ? "1 door" : `${model.shut} doors`, 72, 118, "600", 16, 10, 124, "#cfcfcf");
        return canvas.toDataURL("image/png");
    }

    const rows = model.rows;
    keyTile(ctx, false, ACCENT);
    if (model.focus === "humidity") return humidityKey(canvas, ctx, model, rows);
    if (rows.length === 1) {
        const r = rows[0];
        fittedText(ctx, r.name, 72, 34, "600", 17, 10, 124, r.low ? ALERT : GREY);
        // Temperature and unit centred together.
        ctx.font = `bold 44px ${FONT}`;
        const tw = ctx.measureText(r.temp).width;
        ctx.font = `600 16px ${FONT}`;
        const uw = ctx.measureText(r.tempUnit).width;
        const left = 72 - (tw + 3 + uw) / 2;
        ctx.textAlign = "left";
        legibleText(ctx, r.temp, left, 88, `bold 44px ${FONT}`, r.stale ? OFFLINE : "#ffffff");
        legibleText(ctx, r.tempUnit, left + tw + 3, 66, `600 16px ${FONT}`, GREY);
        dot(ctx, 28, 117, 5, r.comfortColor);
        fittedText(ctx, r.humidity ? `${r.humidity}  ${r.comfort}` : r.comfort, 40, 123, "600", 16, 10, 94, "#e0e0e0");
        return canvas.toDataURL("image/png");
    }
    rows.slice(0, 2).forEach((r, i) => {
        const y = 48 + i * 54;
        ctx.textAlign = "left";
        dot(ctx, 20, y - 4, 3.5, r.comfortColor);
        fittedText(ctx, r.name, 28, y, "600", 13, 9, 106, r.low ? ALERT : GREY);
        const t = r.stale ? "--" : `${r.temp}°`;
        ctx.font = `bold 26px ${FONT}`;
        const hw = r.humidity && !r.stale ? ctx.measureText(r.humidity).width + 10 : 0;
        const tw = ctx.measureText(t).width;
        const left = 72 - (tw + hw) / 2;
        legibleText(ctx, t, left, y + 28, `bold 26px ${FONT}`, r.stale ? OFFLINE : "#ffffff");
        if (hw) legibleText(ctx, r.humidity, left + tw + 10, y + 28, `bold 26px ${FONT}`, HUMID);
    });
    ctx.fillStyle = "rgba(255,255,255,0.12)";
    ctx.fillRect(24, 74, 96, 1);
    keyDots(ctx, model);
    return canvas.toDataURL("image/png");
}

// Power supply ---------------------------------------------------------------

/** Lightning bolt, centred on (cx, cy), height s. */
function boltIcon(ctx, cx, cy, s, color) {
    ctx.save();
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.moveTo(cx + s * 0.08, cy - s * 0.5);
    ctx.lineTo(cx - s * 0.3, cy + s * 0.06);
    ctx.lineTo(cx - s * 0.02, cy + s * 0.06);
    ctx.lineTo(cx - s * 0.1, cy + s * 0.5);
    ctx.lineTo(cx + s * 0.3, cy - s * 0.08);
    ctx.lineTo(cx + s * 0.02, cy - s * 0.08);
    ctx.closePath();
    ctx.fill();
    ctx.restore();
}

/**
 * The mains supply. model: { title, on (true / false / null: unknown), since (how long in this
 * state, "" if not known), lastOutage ("" if none seen) }.
 */
export function renderSupplyDial(model) {
    const [canvas, ctx] = newCanvas(200, 100);
    ctx.textAlign = "left";
    if (model.on == null) {
        topRow(ctx, model.title, OFFLINE, "", GREY);
        fittedText(ctx, "Supply not known", 8, 60, "bold", 20, 13, 184, GREY);
        return canvas.toDataURL("image/png");
    }
    const color = model.on ? GOOD : ALERT;
    topRow(ctx, model.title, color, model.on ? "Mains on" : "POWER CUT", color);
    legibleText(ctx, model.on ? "On for" : "Outage", 8, 38, `600 11px ${FONT}`, GREY);
    fittedText(ctx, model.since || "—", 8, 74, "bold", 34, 18, model.on ? 118 : 184, model.on ? "#ffffff" : ALERT);
    if (model.on && model.lastOutage) {
        ctx.textAlign = "right";
        legibleText(ctx, "Last cut", 194, 38, `600 11px ${FONT}`, GREY);
        fittedText(ctx, model.lastOutage, 194, 70, "bold", 20, 12, 70, "#ffffff");
        ctx.textAlign = "left";
    }
    if (!model.on) legibleText(ctx, "On the inverter", 8, 94, `500 11px ${FONT}`, GREY);
    return canvas.toDataURL("image/png");
}

export function renderSupplyKey(model) {
    const [canvas, ctx] = newCanvas(144, 144);
    // Transparent over the wallpaper, laid out as the energy keys beside it: the bolt and
    // "Mains" at the top, the state large across the key, how long and the last cut below.
    const known = model.on != null;
    const color = !known ? GREY : model.on ? "#30d158" : "#ff453a";
    ctx.save();
    ctx.shadowColor = "rgba(0,0,0,0.55)";
    ctx.shadowBlur = 3;
    boltIcon(ctx, 20, 20, 22, color);
    ctx.restore();
    ctx.textAlign = "left";
    ctx.textBaseline = "alphabetic";
    fittedText(ctx, "Mains", 34, 27, "600", 16, 10, 104, "#d0d0d0");
    ctx.textAlign = "center";
    if (!known) {
        fittedText(ctx, "Not known", 72, 84, "bold", 24, 12, 128, GREY);
        return canvas.toDataURL("image/png");
    }
    fittedText(ctx, model.on ? "On" : "Power cut", 72, 84, "800", model.on ? 50 : 32, 14, 132, color);
    const line = model.since ? (model.on ? `for ${model.since}` : `${model.since} so far`) : "";
    fittedText(ctx, line, 72, 112, "bold", 20, 10, 132, "#ffffff");
    if (model.on && model.lastOutage) fittedText(ctx, `Last cut ${model.lastOutage}`, 72, 135, "600", 15, 9, 132, "#d0d0d0");
    return canvas.toDataURL("image/png");
}
