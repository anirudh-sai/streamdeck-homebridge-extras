// TV Status: fetches an LG TV's status from the helper's /tv and draws the dial strip
// (200 x 100) and key (144 x 144). Transparent background and haloed text, like the
// other strips. The plugin builds the models (TvStatus.fs); this file only draws.

import { helperFetch } from "./HelperAuth.js";

const FONT = "-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif";
const GREY = "#9e9e9e";

/** Chip colours: background, text. */
const CHIP = {
    sdr: ["rgba(158,158,158,0.28)", "#e0e0e0"],
    hdr: ["rgba(255,193,7,0.30)", "#ffd54f"],
    dv: ["rgba(171,71,188,0.38)", "#e1bee7"],
    game: ["rgba(76,175,80,0.32)", "#a5d6a7"],
    hgig: ["rgba(0,188,212,0.32)", "#80deea"],
    tm: ["rgba(120,144,156,0.32)", "#cfd8dc"],
};

/**
 * Every TV the helper reads: { tvs: [...] }, or { error }.
 */
export async function fetchTvStatus(helperUrl) {
    if (!helperUrl) return { error: "Set the helper URL" };
    const base = helperUrl.replace(/\/+$/, "");
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 6000);
    try {
        const response = await helperFetch(`${base}/tv`, { signal: controller.signal, cache: "no-store" });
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

/** Text shrunk from max to min size to fit, then cut with an ellipsis if still too long. */
function fittedText(ctx, text, x, y, weight, max, min, maxWidth, color) {
    let size = max;
    for (; size > min; size--) {
        ctx.font = `${weight} ${size}px ${FONT}`;
        if (ctx.measureText(text).width <= maxWidth) break;
    }
    const font = `${weight} ${size}px ${FONT}`;
    ctx.font = font;
    legibleText(ctx, ellipsis(ctx, text, maxWidth), x, y, font, color);
}

function statusDot(ctx, x, y, on) {
    ctx.beginPath();
    ctx.arc(x, y, 5, 0, Math.PI * 2);
    ctx.fillStyle = "rgba(0,0,0,0.35)";
    ctx.fill();
    ctx.beginPath();
    ctx.arc(x, y, 4, 0, Math.PI * 2);
    ctx.fillStyle = on ? "#4caf50" : "#757575";
    ctx.fill();
}

function pill(ctx, x, y, w, h, fill) {
    const r = h / 2;
    ctx.beginPath();
    ctx.arc(x + r, y + r, r, Math.PI / 2, (3 * Math.PI) / 2);
    ctx.arc(x + w - r, y + r, r, (3 * Math.PI) / 2, Math.PI / 2);
    ctx.closePath();
    ctx.fillStyle = fill;
    ctx.fill();
}

/** Lays chips out from x in rows of maxWidth. Returns nothing; draws. */
function drawChips(ctx, chips, x, y, maxWidth, size, rowGap) {
    const h = size + 8;
    const font = `bold ${size}px ${FONT}`;
    ctx.font = font;
    let cx = x;
    let cy = y;
    for (const chip of chips) {
        const [bg, fg] = CHIP[chip.kind] || CHIP.sdr;
        let w = ctx.measureText(chip.text).width + size + 2;
        if (cx > x && cx + w > x + maxWidth) {
            cx = x;
            cy += h + rowGap;
        }
        w = Math.min(w, maxWidth);
        pill(ctx, cx, cy, w, h, bg);
        ctx.fillStyle = fg;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(ellipsis(ctx, chip.text, w - size), cx + w / 2, cy + h / 2 + 0.5);
        ctx.textAlign = "left";
        ctx.textBaseline = "alphabetic";
        cx += w + 4;
    }
}

/** "OFF" / "SCREEN OFF" at the top right, ending at x. Returns its width. */
function powerTag(ctx, text, x, y, size) {
    if (!text) return 0;
    ctx.font = `bold ${size}px ${FONT}`;
    ctx.textAlign = "right";
    legibleText(ctx, text, x, y, ctx.font, GREY);
    ctx.textAlign = "left";
    return ctx.measureText(text).width + 6;
}

/**
 * model: { title, on, message, power, input, isApp, chips: [{ text, kind }] }
 * power: "OFF", "SCREEN OFF" or "". message: shown instead of the input when set.
 */
export function renderDial(model) {
    const [canvas, ctx] = newCanvas(200, 100);
    statusDot(ctx, 12, 15, model.on);
    const tag = powerTag(ctx, model.power, 194, 19, 11);
    fittedText(ctx, model.title, 22, 19, "500", 12, 10, 172 - tag, "#d0d0d0");

    if (model.message) {
        fittedText(ctx, model.message, 8, 58, "bold", 16, 10, 184, GREY);
        return canvas.toDataURL("image/png");
    }
    if (!model.on) {
        ctx.textAlign = "center";
        legibleText(ctx, "TV off", 100, 62, `bold 22px ${FONT}`, GREY);
        ctx.textAlign = "left";
        return canvas.toDataURL("image/png");
    }

    fittedText(ctx, model.input || "—", 8, 52, "bold", 24, 13, 184, "#ffffff");
    drawChips(ctx, model.chips, 8, 68, 186, 11, 3);
    return canvas.toDataURL("image/png");
}

export function renderKey(model) {
    const [canvas, ctx] = newCanvas(144, 144);
    statusDot(ctx, 14, 20, model.on);
    fittedText(ctx, model.title, 26, 25, "600", 15, 10, 110, "#d0d0d0");

    if (model.message) {
        ctx.textAlign = "center";
        fittedText(ctx, model.message, 72, 80, "bold", 16, 9, 132, GREY);
        return canvas.toDataURL("image/png");
    }
    if (!model.on) {
        ctx.textAlign = "center";
        legibleText(ctx, "OFF", 72, 86, `bold 30px ${FONT}`, GREY);
        return canvas.toDataURL("image/png");
    }

    ctx.textAlign = "center";
    fittedText(ctx, model.input || "—", 72, 66, "bold", 26, 12, 132, "#ffffff");
    ctx.textAlign = "left";
    if (model.power) {
        ctx.textAlign = "center";
        legibleText(ctx, model.power, 72, 84, `bold 11px ${FONT}`, GREY);
        ctx.textAlign = "left";
    }
    drawChips(ctx, model.chips, 8, 94, 128, 12, 4);
    return canvas.toDataURL("image/png");
}
