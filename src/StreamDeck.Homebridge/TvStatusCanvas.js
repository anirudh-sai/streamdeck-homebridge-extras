// TV Status: fetches an LG TV's status from the helper's /tv and draws the dial strip
// (200 x 100) and key (144 x 144). Transparent background and haloed text, like the
// other strips. The plugin builds the models (TvStatus.fs); this file only draws.

import { helperFetch } from "./HelperAuth.js";
import { brandMark, speakerGlyph, sunGlyph, wavesFor } from "./Glyphs.js";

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
    // SCREEN OFF as the scene status's AUTO ON off pill: dark under a red tint, red text.
    off: [["rgba(0,0,0,0.65)", "rgba(255,69,58,0.22)"], "#ff453a"],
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

/**
 * Asks the helper to switch the TV to an input. Resolves to "" or an error text; never rejects.
 */
export async function switchTvInput(helperUrl, tvId, inputId) {
    if (!helperUrl) return "Set the helper URL";
    const base = helperUrl.replace(/\/+$/, "");
    const query = `tv=${encodeURIComponent(tvId || "")}&input=${encodeURIComponent(inputId)}`;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 6000);
    try {
        const response = await helperFetch(`${base}/tv/input?${query}`, { method: "POST", signal: controller.signal });
        if (response.ok) return "";
        if (response.status === 404) return "Helper too old: update it";
        return (await response.text()) || `Helper error ${response.status}`;
    } catch (e) {
        return "Helper offline";
    } finally {
        clearTimeout(timer);
    }
}

/**
 * Asks the helper to set the TV's own volume (0-100). Resolves to "" or an error text; never rejects.
 */
export async function setTvVolume(helperUrl, tvId, level) {
    if (!helperUrl) return "Set the helper URL";
    const base = helperUrl.replace(/\/+$/, "");
    const query = `tv=${encodeURIComponent(tvId || "")}&level=${Math.round(level)}`;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 6000);
    try {
        const response = await helperFetch(`${base}/tv/volume?${query}`, { method: "POST", signal: controller.signal });
        if (response.ok) return "";
        if (response.status === 404) return "Helper too old: update it";
        return (await response.text()) || `Helper error ${response.status}`;
    } catch (e) {
        return "Helper offline";
    } finally {
        clearTimeout(timer);
    }
}

/** Changes whenever the drawing would change. */
// Status page icon at the top right: the Apple TV app's icon (loaded from the helper, kept
// here; the plugin redraws once it arrives) or a drawn HDMI plug.
const appIcons = new Map(); // url -> { image, failedAt }
let iconRedraw = () => {};

/** The plugin's redraw, called when an app icon has loaded. */
export function onIconLoaded(redraw) {
    iconRedraw = redraw;
}

function appIcon(url) {
    const entry = appIcons.get(url);
    if (entry) {
        if (entry.failedAt && Date.now() - entry.failedAt > 60000) appIcons.delete(url);
        else return entry.image;
    }
    if (appIcons.size > 40) appIcons.clear();
    const fresh = { image: null, failedAt: 0 };
    appIcons.set(url, fresh);
    helperFetch(url, { cache: "no-store" })
        .then((response) => (response.ok ? response.blob() : null))
        .then((blob) => (blob ? createImageBitmap(blob) : null))
        .catch(() => null)
        .then((image) => {
            if (image) {
                fresh.image = image;
                iconRedraw();
            } else fresh.failedAt = Date.now();
        });
    return null;
}

/** The icon model.icon names: "app:<url>" or "hdmi". Returns its width (0: none). */
function statusIcon(ctx, model, right, top, size) {
    const icon = model.icon || "";
    if (icon.startsWith("app:")) {
        const image = appIcon(icon.substring(4));
        if (!image) return 0;
        ctx.save();
        ctx.beginPath();
        ctx.roundRect(right - size, top, size, size, size * 0.22);
        ctx.clip();
        ctx.drawImage(image, right - size, top, size, size);
        ctx.restore();
        return size;
    }
    if (icon === "hdmi") {
        // HDMI plug face: the wide-top, chamfered-bottom outline with the contact bar.
        const w = size * 1.25;
        const h = size * 0.62;
        const x = right - w;
        const y = top + (size - h) / 2;
        const c = h * 0.38;
        ctx.save();
        ctx.lineWidth = Math.max(1.4, size * 0.08);
        ctx.lineJoin = "round";
        ctx.strokeStyle = "#d0d0d0";
        ctx.beginPath();
        ctx.moveTo(x, y);
        ctx.lineTo(x + w, y);
        ctx.lineTo(x + w, y + h - c);
        ctx.lineTo(x + w - c, y + h);
        ctx.lineTo(x + c, y + h);
        ctx.lineTo(x, y + h - c);
        ctx.closePath();
        ctx.stroke();
        ctx.fillStyle = "#d0d0d0";
        ctx.fillRect(x + w * 0.2, y + h * 0.34, w * 0.6, h * 0.22);
        ctx.restore();
        return w;
    }
    return 0;
}

export function signature(model) {
    const icon = model.icon || "";
    const ready = icon.startsWith("app:") ? !!(appIcons.get(icon.substring(4)) || {}).image : true;
    return JSON.stringify(model) + (ready ? "" : "|loading");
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
    // A dark outline and shadow: keys are transparent, over any wallpaper.
    ctx.save();
    ctx.shadowColor = "rgba(0,0,0,0.7)";
    ctx.shadowBlur = 3;
    ctx.lineWidth = 2;
    ctx.strokeStyle = "rgba(0,0,0,0.4)";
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
    for (const f of Array.isArray(fill) ? fill : [fill]) {
        ctx.fillStyle = f;
        ctx.fill();
    }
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
        const brand = brandMark(ctx, chip.kind, 0, 0, size, true);
        ctx.font = font;
        let w = brand || ctx.measureText(chip.text).width + size + 2;
        if (cx > x && cx + w > x + maxWidth) {
            cx = x;
            cy += h + rowGap;
        }
        if (brand) {
            // Dolby Vision and HDR10 as their marks, not chips.
            brandMark(ctx, chip.kind, cx, cy + h / 2, size);
            ctx.font = font;
            cx += w + 6;
            continue;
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

/**
 * One row of chips from x, never wrapping: the text shrinks (down to 8 px) and the padding
 * tightens until all fit in maxWidth.
 */
function drawChipRow(ctx, chips, x, y, maxWidth, size) {
    const gap = 3;
    let fit = size;
    for (; fit > 8; fit--) {
        const widths = chips.map((chip) => {
            const brand = brandMark(ctx, chip.kind, 0, 0, fit, true);
            ctx.font = `bold ${fit}px ${FONT}`;
            return brand ? brand + 3 : ctx.measureText(chip.text).width + fit * 0.8 + 2;
        });
        const total = widths.reduce((a, b) => a + b, 0) + gap * (chips.length - 1);
        if (total <= maxWidth) break;
    }
    const h = size + 8;
    ctx.font = `bold ${fit}px ${FONT}`;
    let cx = x;
    for (const chip of chips) {
        const [bg, fg] = CHIP[chip.kind] || CHIP.sdr;
        const brand = brandMark(ctx, chip.kind, 0, 0, fit, true);
        if (brand) {
            // Dolby Vision and HDR10 as their marks, not chips.
            if (cx + brand > x + maxWidth) break;
            brandMark(ctx, chip.kind, cx, y + h / 2, fit);
            ctx.font = `bold ${fit}px ${FONT}`;
            cx += brand + 3 + gap;
            continue;
        }
        ctx.font = `bold ${fit}px ${FONT}`;
        const w = Math.min(ctx.measureText(chip.text).width + fit * 0.8 + 2, x + maxWidth - cx);
        if (w <= h) break;
        pill(ctx, cx, y, w, h, bg);
        ctx.fillStyle = fg;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(ellipsis(ctx, chip.text, w - 4), cx + w / 2, y + h / 2 + 0.5);
        ctx.textAlign = "left";
        ctx.textBaseline = "alphabetic";
        cx += w + gap;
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
 * model (status pane): { title, on, message, power, input, isApp, mode, brightness, chips: [{ text, kind }] }
 * model (inputs pane): { title, on, page: "inputs", message, browsing, headline, focus, items: [{ name, active, cursor }] }
 * power: "OFF", "SCREEN OFF" or "". message: shown instead of the input when set.
 */
export function renderDial(model) {
    const [canvas, ctx] = newCanvas(200, 100);
    statusDot(ctx, 12, 15, model.on);
    const tag = powerTag(ctx, model.power, 194, 19, 11);
    const iconW = !model.page || model.page === "status" ? statusIcon(ctx, model, 194 - tag, 5, 18) : 0;
    fittedText(ctx, model.title, 22, 19, "500", 12, 10, 172 - tag - (iconW ? iconW + 6 : 0), "#d0d0d0");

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

    if (model.page === "inputs") return inputsDial(canvas, ctx, model);
    if (model.page === "brightness") return levelDial(canvas, ctx, model, "BRIGHTNESS", "sun", "#ffd54f");
    if (model.page === "volume") return levelDial(canvas, ctx, model, "VOLUME", "speaker", "#4fc3f7");
    if (model.page === "info") return infoDial(canvas, ctx, model);

    // Brightness on top, volume under it, at the right.
    let right = 0;
    let line = model;
    if (model.brightness || model.volume) {
        ctx.textAlign = "right";
        const levels = [model.brightness && ["sun", model.brightness], model.volume && ["speaker", model.volume]].filter(Boolean);
        ctx.font = `bold 16px ${FONT}`;
        let widest = 0;
        levels.forEach(([icon, text], i) => {
            const y = 40 + i * 21;
            legibleText(ctx, text, 194, y, `bold 16px ${FONT}`, text === "Muted" ? MUTED : "#ffffff");
            ctx.font = `bold 16px ${FONT}`;
            const tw = ctx.measureText(text).width;
            const gw = levelGlyph(ctx, icon, 194 - tw - 4 - 15, y - 6, 15, "#ffffff", text);
            widest = Math.max(widest, tw + 4 + gw);
        });
        ctx.textAlign = "left";
        right = widest + 10;
        line = { ...model, brightness: "", volume: "" };
    }
    fittedText(ctx, model.input || "—", 8, 45, "bold", 22, 13, 184 - right, "#ffffff");
    modeLine(ctx, line, 8, 61, 186 - right, 12);
    drawChipRow(ctx, model.chips, 8, 70, 186, 14);
    return canvas.toDataURL("image/png");
}

const MUTED = "#ff8a80";

/** The sun or speaker glyph for a level ("80%": the speaker shows waves to match; "Muted": crossed out). */
function levelGlyph(ctx, icon, x, cy, size, color, text) {
    if (icon === "sun") return sunGlyph(ctx, x, cy, size, color);
    if (text === "Muted") return speakerGlyph(ctx, x, cy, size, MUTED, 3, true);
    return speakerGlyph(ctx, x, cy, size, color, wavesFor(parseFloat(text)));
}

/** "Filmmaker" (the picture mode) on the left; the levels are drawn at the right. */
function modeLine(ctx, model, x, y, width, size) {
    if (model.mode) fittedText(ctx, model.mode, x, y, "500", size, 9, width, GREY);
}

/** Page name at the top right. */
function pageTag(ctx, text) {
    ctx.textAlign = "right";
    legibleText(ctx, text, 194, 19, `600 10px ${FONT}`, GREY);
    ctx.textAlign = "left";
}

/** Brightness / volume page: the level large, a bar, and (brightness) the picture mode it belongs to. */
function levelDial(canvas, ctx, model, tag, icon, color) {
    pageTag(ctx, tag);
    if (model.message) {
        fittedText(ctx, model.message, 8, 58, "bold", 16, 10, 184, GREY);
        return canvas.toDataURL("image/png");
    }
    const gw = levelGlyph(ctx, icon, 8, 41, 24, "#ffffff", model.text);
    legibleText(ctx, model.text, 8 + gw + 6, 50, `bold 26px ${FONT}`, model.text === "Muted" ? MUTED : "#ffffff");
    // Room left of the large level, for the sound output at the right.
    ctx.font = `bold 26px ${FONT}`;
    const room = Math.max(40, 186 - (8 + gw + 6 + ctx.measureText(model.text).width + 6));
    if (model.page === "volume") {
        // Where the sound goes, above the bar at the right, as on the Input page.
        if (model.earc) {
            const text = model.earc === "none" ? "eARC: OFF" : "eARC: ON";
            ctx.font = `bold 11px ${FONT}`;
            const w = ctx.measureText(text).width + 13;
            drawChips(ctx, [{ text, kind: model.earc === "none" ? "sdr" : "game" }], 194 - w, 24, w, 11, 0);
        }
        if (model.sound) {
            ctx.textAlign = "right";
            fittedText(ctx, model.sound, 194, 58, "500", 11, 8, Math.min(94, room), GREY);
            ctx.textAlign = "left";
        }
    } else if (model.mode) {
        ctx.textAlign = "right";
        fittedText(ctx, model.mode, 194, 50, "500", 11, 9, 90, GREY);
        ctx.textAlign = "left";
    }
    // Bar: track, then the level.
    const x = 8, y = 66, w = 184, h = 8;
    pill(ctx, x, y, w, h, "rgba(255,255,255,0.18)");
    const level = Math.max(0, Math.min(100, model.level || 0));
    if (level > 0) pill(ctx, x, y, Math.max(h, (w * level) / 100), h, model.text === "Muted" ? "rgba(255,255,255,0.35)" : color);
    legibleText(ctx, "Turn to adjust", 8, 92, `500 10px ${FONT}`, GREY);
    return canvas.toDataURL("image/png");
}

/** Input info page: the port (HDMI 1), the input's name, eARC and where the sound goes. */
function infoDial(canvas, ctx, model) {
    pageTag(ctx, "INPUT");
    fittedText(ctx, model.port || "—", 8, 45, "bold", 22, 13, 110, "#ffffff");
    if (model.name) {
        ctx.textAlign = "right";
        fittedText(ctx, model.name, 194, 45, "600", 14, 10, 80, "#d0d0d0");
        ctx.textAlign = "left";
    }
    const chips = [];
    // eARC / ARC: the sound goes out to a receiver or soundbar now. NO eARC: it does not.
    if (model.earc === "earc" || model.earc === "arc") chips.push({ text: "eARC: ON", kind: "game" });
    else if (model.earc === "none") chips.push({ text: "eARC: OFF", kind: "sdr" });
    drawChips(ctx, chips, 8, 58, 186, 11, 3);
    if (model.sound) {
        const gw = speakerGlyph(ctx, 8, 90, 11, "#d0d0d0");
        legibleText(ctx, model.sound, 8 + gw + 4, 94, `500 11px ${FONT}`, "#d0d0d0");
    }
    return canvas.toDataURL("image/png");
}

/** Inputs pane: the picked (or current) input large, then a row of input chips. */
function inputsDial(canvas, ctx, model) {
    if (!model.browsing) pageTag(ctx, "INPUTS");
    if (model.browsing) {
        ctx.textAlign = "right";
        legibleText(ctx, "Release to switch", 194, 19, `600 11px ${FONT}`, "#2f7bf5");
        ctx.textAlign = "left";
    }
    if (model.message) {
        fittedText(ctx, model.message, 8, 58, "bold", 16, 10, 184, GREY);
        return canvas.toDataURL("image/png");
    }
    fittedText(ctx, model.headline || "—", 8, 46, "bold", 22, 13, 184, model.browsing ? "#2f7bf5" : "#ffffff");

    // Up to 4 chips, keeping the focused input in view.
    const max = 4;
    const items = model.items;
    const start = items.length <= max ? 0 : Math.max(0, Math.min(items.length - max, model.focus - Math.floor(max / 2)));
    const shown = items.slice(start, start + max);
    const gap = 4;
    // Room at the ends for the arrows when there are more inputs than fit.
    const left = items.length > max ? 12 : 8;
    const width = items.length > max ? 176 : 184;
    const w = (width - gap * (shown.length - 1)) / Math.max(1, shown.length);
    shown.forEach((item, i) => {
        const x = left + i * (w + gap);
        const y = 60;
        const h = 26;
        ctx.beginPath();
        if (ctx.roundRect) ctx.roundRect(x, y, w, h, 6);
        else ctx.rect(x, y, w, h);
        ctx.fillStyle = item.cursor ? "#2f7bf5" : "rgba(255,255,255,0.10)";
        ctx.fill();
        if (item.active) {
            ctx.lineWidth = 2;
            ctx.strokeStyle = "#4caf50";
            ctx.stroke();
        }
        ctx.textAlign = "center";
        fittedText(ctx, item.name, x + w / 2, y + 17, "600", 11, 8, w - 6, "#ffffff");
        ctx.textAlign = "left";
    });
    // More inputs than fit: small arrows at the ends.
    if (start > 0) legibleText(ctx, "‹", 2, 78, `bold 13px ${FONT}`, GREY);
    if (start + max < items.length) legibleText(ctx, "›", 192, 78, `bold 13px ${FONT}`, GREY);
    return canvas.toDataURL("image/png");
}

export function renderKey(model) {
    const [canvas, ctx] = newCanvas(144, 144);
    statusDot(ctx, 14, 20, model.on);
    const iconW = model.on && !model.message ? statusIcon(ctx, model, 136, 8, 24) : 0;
    fittedText(ctx, model.title, 26, 25, "600", 15, 10, 110 - (iconW ? iconW + 4 : 0), "#d0d0d0");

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
    fittedText(ctx, model.input || "—", 72, 60, "bold", 24, 12, 132, "#ffffff");
    ctx.textAlign = "left";
    // SCREEN OFF takes the picture mode's place on a key.
    // With both levels shown there is no room for the picture mode.
    const keyModel = model.power ? { ...model, mode: model.power } : model;
    modeLine(ctx, model.brightness && model.volume && !model.power ? { ...keyModel, mode: "" } : keyModel, 8, 80, 128, 12);
    drawChips(ctx, model.chips, 8, 90, 128, 12, 4);
    return canvas.toDataURL("image/png");
}
