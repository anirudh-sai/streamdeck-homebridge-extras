// Draws the air purifier dial strip (200 x 100) and keys (144 x 144) as PNG images.
// Transparent background and haloed text, like the other strips. The plugin builds the
// models (Purifier.fs / PluginAgent.fs); this file only draws.

import { renderAirQuality } from "./AirQualityCanvas.js";

const FONT = "-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif";
const GREY = "#9e9e9e";
const ACCENT = "#80deea";
const NIGHT = "#b39ddb";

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

/** Shrinks text from max to min px to fit maxWidth, then cuts it short with "…". */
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

/** Rising bars, filled up to the level. */
function fanBars(ctx, x, y, height, level, top, color, maxWidth) {
    const count = Math.max(1, Math.min(10, top || 10));
    const gap = 2;
    const width = Math.min(height * 0.32, (maxWidth - gap * (count - 1)) / count);
    for (let i = 0; i < count; i++) {
        const h = height * (0.3 + (0.7 * (i + 1)) / count);
        roundedPath(ctx, x + i * (width + gap), y + height - h, width, h, 1.5);
        ctx.fillStyle = level != null && i < level ? color : "rgba(255,255,255,0.18)";
        ctx.fill();
    }
}

/** Rounded label, lit (filled) when on; size is its font size (height in proportion).
 * Returns the next chip's right edge. */
function chip(ctx, text, right, y, on, color, size = 10) {
    ctx.font = `bold ${size}px ${FONT}`;
    const pad = Math.round(size / 2);
    const h = Math.round(size * 1.6);
    const w = ctx.measureText(text).width + pad * 2;
    const x = right - w;
    roundedPath(ctx, x, y, w, h, Math.round(h / 3));
    ctx.fillStyle = on ? color : "rgba(255,255,255,0.12)";
    ctx.fill();
    ctx.fillStyle = on ? "#000000" : "#bdbdbd";
    ctx.textAlign = "left";
    ctx.fillText(text, x + pad, y + h / 2 + size * 0.36);
    return x - 5;
}

function filterColor(life, change) {
    if (change || (life != null && life <= 10)) return "#ef5350";
    if (life != null && life <= 30) return "#ffb300";
    return "#66bb6a";
}

function modeText(model) {
    if (!model.on) return ["Off", GREY];
    if (model.night) return ["Night", NIGHT];
    if (model.auto) return ["Auto", ACCENT];
    return ["Manual", "#e0e0e0"];
}

// Dial strip ---------------------------------------------------------------

/** Top row: power light, name, and on the right the mode (or the page name). */
/** On: the air quality rating's colour. Green when there is no graded rating (no data, neutral). */
function qualityDotColor(model) {
    const c = (model.ratingColor || "").toLowerCase();
    return model.rating && c && c !== "#757575" && c !== "#ffffff" ? model.ratingColor : "#4caf50";
}

function topRow(ctx, model, right, rightColor) {
    dot(ctx, 12, 15, 4, model.on ? qualityDotColor(model) : "#757575");
    ctx.textAlign = "right";
    ctx.font = `bold 13px ${FONT}`;
    const w = ctx.measureText(right).width;
    legibleText(ctx, right, 194, 20, `bold 13px ${FONT}`, rightColor);
    ctx.textAlign = "left";
    fittedText(ctx, model.title, 22, 19, "500", 12, 10, 164 - w, "#d0d0d0");
}

/** Main page: fan speed, PM2.5 and rating, then the mode chips. */
function drawMain(ctx, model) {
    const [mode, modeColor] = modeText(model);
    topRow(ctx, model, mode, modeColor);

    // Fan speed, large: AUTO or the level. Accent while being turned.
    ctx.save();
    if (!model.on) ctx.globalAlpha = 0.45;
    legibleText(ctx, "Fan", 8, 38, `600 11px ${FONT}`, GREY);
    const fanColor = model.adjusting ? ACCENT : "#ffffff";
    if (model.auto) {
        fittedText(ctx, "AUTO", 8, 70, "bold", 30, 20, 96, model.adjusting ? ACCENT : modeColor);
    } else {
        const w = fittedText(ctx, model.level != null ? String(model.level) : "--", 8, 72, "bold", 38, 24, 60, fanColor);
        legibleText(ctx, `/ ${model.top}`, 8 + w + 5, 72, `600 13px ${FONT}`, GREY);
    }
    ctx.restore();

    // Air on the right: rating, then PM2.5 and PM10 side by side (PM10 only when the
    // purifier reports it).
    ctx.textAlign = "right";
    fittedText(ctx, model.rating, 194, 40, "bold", 14, 10, 82, model.ratingColor);
    const hasPm10 = model.pm10 != null && model.pm10 !== "" && model.pm10 !== "--";
    const pm25Right = hasPm10 ? 150 : 194;
    legibleText(ctx, "PM2.5", pm25Right, 54, `600 10px ${FONT}`, GREY);
    fittedText(ctx, model.pm25, pm25Right, 74, "bold", 22, 14, 42, model.pm25Color);
    if (hasPm10) {
        legibleText(ctx, "PM10", 194, 54, `600 10px ${FONT}`, GREY);
        fittedText(ctx, model.pm10, 194, 74, "bold", 22, 14, 40, model.pm10Color);
    }
    ctx.textAlign = "left";

    // Bottom: fan bars (manual), then Night and Monitoring chips.
    ctx.save();
    if (!model.on) ctx.globalAlpha = 0.45;
    if (!model.auto) fanBars(ctx, 8, 80, 14, model.level, model.top, ACCENT, 60);
    ctx.restore();
    let right = 194;
    // Big enough to read at a glance (the bottom of the dial is theirs: no page dots).
    if (model.monitoring != null) right = chip(ctx, "Monitor", right, 79, model.monitoring, "#a5d6a7", 11.5);
    if (model.night != null) right = chip(ctx, "Night", right, 79, model.night, NIGHT, 11.5);
}

/**
 * Air page: drawn by the Air Quality action's own code, so it looks the same (rating with
 * its dot, name top right, large PM2.5 and PM10). Text that does not fit is shrunk and cut
 * short with "…" (no scroll here: the strip is redrawn from the poll).
 */
function airPage(model) {
    return renderAirQuality(
        {
            title: model.title,
            rating: model.rating,
            ratingColor: model.ratingColor,
            pm25: model.pm25,
            pm25Color: model.pm25Color,
            pm10: model.pm10,
            pm10Color: model.pm10Color,
            unit: "µg/m³",
        },
        "purifier:" + model.title,
        null,
    );
}

/** Filter page: life left, as a number and a bar, and whether it needs changing. */
function drawFilter(ctx, model) {
    topRow(ctx, model, "Filter", GREY);
    const color = filterColor(model.filter, model.filterChange);
    fittedText(ctx, model.filter != null ? `${Math.round(model.filter)}%` : "--", 8, 64, "bold", 34, 22, 100, color);
    ctx.textAlign = "right";
    const note = model.filterChange ? "Replace filter" : model.filter != null && model.filter <= 10 ? "Replace soon" : "Life left";
    fittedText(ctx, note, 194, 60, "600", 13, 10, 90, model.filterChange ? "#ef5350" : GREY);
    ctx.textAlign = "left";
    roundedPath(ctx, 8, 76, 186, 9, 4);
    ctx.fillStyle = "rgba(255,255,255,0.15)";
    ctx.fill();
    if (model.filter != null) {
        roundedPath(ctx, 8, 76, Math.max(4, (186 * Math.max(0, Math.min(100, model.filter))) / 100), 9, 4);
        ctx.fillStyle = color;
        ctx.fill();
    }
}

/**
 * model: { title, on, auto, level, top, night, monitoring, rating, ratingColor, pm25,
 *          pm25Color, pm10, pm10Color, filter, filterChange, page, pages, adjusting, message }
 * night / monitoring are true, false or null (null: the purifier does not have it).
 */
/** Press and turn: the toggles (Night mode, continuous monitoring), the picked one ringed;
 *  each shows whether it is on now. Release toggles the picked one. */
function drawPicker(ctx, model) {
    topRow(ctx, model, "", GREY);
    const rows = model.picker;
    const h = 26;
    const top = 50 - (rows.length * h) / 2 + 4;
    rows.forEach((r, i) => {
        const y = top + i * h;
        roundedPath(ctx, 6, y, 188, h - 4, 7);
        ctx.fillStyle = r.picked ? "rgba(128,222,234,0.22)" : "rgba(255,255,255,0.06)";
        ctx.fill();
        if (r.picked) {
            ctx.lineWidth = 2;
            ctx.strokeStyle = ACCENT;
            ctx.stroke();
        }
        ctx.textAlign = "left";
        legibleText(ctx, r.name, 14, y + 16, `bold 14px ${FONT}`, "#ffffff");
        chip(ctx, r.on ? "ON" : "OFF", 188, y + 3, r.on, r.name.startsWith("Night") ? NIGHT : "#a5d6a7");
    });
    ctx.textAlign = "center";
    legibleText(ctx, "Release to toggle", 100, 96, `600 10px ${FONT}`, ACCENT);
}

export function renderDial(model) {
    const [canvas, ctx] = newCanvas(200, 100);
    if (model.message) {
        topRow(ctx, { title: model.title || "Purifier", on: false }, "", GREY);
        fittedText(ctx, model.message, 8, 60, "bold", 20, 13, 184, GREY);
        return canvas.toDataURL("image/png");
    }
    if (model.picker && model.picker.length) {
        drawPicker(ctx, model);
        return canvas.toDataURL("image/png");
    }
    if (model.page === 1) return airPage(model);
    if (model.page === 2) drawFilter(ctx, model);
    else drawMain(ctx, model);
    return canvas.toDataURL("image/png");
}

// Keys ---------------------------------------------------------------------

function powerGlyph(ctx, cx, cy, r, color) {
    ctx.save();
    ctx.strokeStyle = color;
    ctx.lineWidth = r * 0.22;
    ctx.lineCap = "round";
    ctx.beginPath();
    ctx.arc(cx, cy, r, -Math.PI * 0.32, Math.PI * 1.32);
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(cx, cy - r * 1.15);
    ctx.lineTo(cx, cy - r * 0.2);
    ctx.stroke();
    ctx.restore();
}

function chevron(ctx, cx, cy, size, up, color) {
    ctx.save();
    ctx.strokeStyle = color;
    ctx.lineWidth = size * 0.22;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    const d = up ? -1 : 1;
    ctx.beginPath();
    ctx.moveTo(cx - size, cy - (d * size) / 2);
    ctx.lineTo(cx, cy + (d * size) / 2);
    ctx.lineTo(cx + size, cy - (d * size) / 2);
    ctx.stroke();
    ctx.restore();
}

/** Text that reads on any wallpaper (keys are transparent): a dark outline and shadow. */
function strongText(ctx, text, x, y, font, color) {
    ctx.font = font;
    ctx.lineJoin = "round";
    ctx.save();
    ctx.shadowColor = "rgba(0,0,0,0.9)";
    ctx.shadowBlur = 6;
    ctx.lineWidth = 4;
    ctx.strokeStyle = "rgba(0,0,0,0.8)";
    ctx.strokeText(text, x, y);
    ctx.restore();
    ctx.fillStyle = color;
    ctx.fillText(text, x, y);
}

/** strongText shrunk from max to min px to fit, then cut short with "…". */
function strongFitted(ctx, text, x, y, weight, max, min, maxWidth, color) {
    let size = max;
    for (; size > min; size--) {
        ctx.font = `${weight} ${size}px ${FONT}`;
        if (ctx.measureText(text).width <= maxWidth) break;
    }
    const font = `${weight} ${size}px ${FONT}`;
    ctx.font = font;
    strongText(ctx, ellipsis(ctx, text, maxWidth), x, y, font, color);
}

function shadowed(ctx, draw) {
    ctx.save();
    ctx.shadowColor = "rgba(0,0,0,0.9)";
    ctx.shadowBlur = 6;
    draw();
    ctx.restore();
}

/** Ring around a key whose setting is on (as on the Scene Controller keys). */
function ring(ctx, color) {
    ctx.save();
    ctx.shadowColor = "rgba(0,0,0,0.8)";
    ctx.shadowBlur = 4;
    ctx.lineWidth = 3;
    roundedPath(ctx, 4, 4, 136, 136, 22);
    ctx.strokeStyle = color;
    ctx.stroke();
    ctx.restore();
}

/** Header: a status dot and a small title at the top left. */
function header(ctx, title, dotColor, maxWidth) {
    dot(ctx, 16, 20, 5, dotColor);
    ctx.textAlign = "left";
    strongFitted(ctx, title, 28, 25, "600", 15, 10, maxWidth || 98, "#ffffff");
    ctx.textAlign = "center";
}

/** The small line at the bottom. */
function footer(ctx, text, color) {
    ctx.textAlign = "center";
    strongFitted(ctx, text, 72, 128, "600", 14, 10, 130, color || "#e0e0e0");
}

function fanText(model) {
    if (!model.on) return ["Off", GREY];
    if (model.auto) return ["AUTO", ACCENT];
    return [model.level != null ? String(model.level) : "--", "#ffffff"];
}

/** Info key: one reading per press, like the purifier's info button. */
function infoContent(model) {
    switch (model.info) {
        case 1:
            return ["PM2.5", model.pm25, model.pm25Color, "µg/m³"];
        case 2:
            return ["PM10", model.pm10, model.pm10Color, "µg/m³"];
        case 3:
            return [
                "Filter",
                model.filter != null ? `${Math.round(model.filter)}%` : "--",
                filterColor(model.filter, model.filterChange),
                model.filterChange ? "Replace" : "life left",
            ];
        default:
            return ["Air", model.rating, model.ratingColor, ""];
    }
}

/**
 * model: { kind: power | fan | fan_up | fan_down | toggle | info, title, on, lit, auto,
 *          level, top, label, rating, ratingColor, pm25, pm25Color, pm10, pm10Color,
 *          filter, filterChange, info, message }
 */
export function renderKey(model) {
    const [canvas, ctx] = newCanvas(144, 144);
    const title = model.title || "Purifier";
    const [fan, fanColor] = fanText(model);

    if (model.message) {
        header(ctx, title, GREY);
        strongFitted(ctx, model.message, 72, 82, "bold", 18, 11, 128, "#e0e0e0");
        return canvas.toDataURL("image/png");
    }

    switch (model.kind) {
        case "power": {
            if (model.on) ring(ctx, "#4caf50");
            header(ctx, title, model.on ? "#4caf50" : GREY, 84);
            shadowed(ctx, () => powerGlyph(ctx, 122, 21, 7, model.on ? "#4caf50" : GREY));
            strongFitted(ctx, fan, 72, 84, "bold", 36, 18, 128, fanColor);
            if (model.on) {
                const text = model.pm25 === "--" ? model.rating : `${model.rating} · ${model.pm25}`;
                ctx.font = `600 14px ${FONT}`;
                const w = Math.min(ctx.measureText(text).width, 112);
                dot(ctx, 72 - w / 2 - 8, 123, 4, model.ratingColor);
                strongFitted(ctx, text, 72 + 5, 128, "600", 14, 10, 112, "#e0e0e0");
            } else footer(ctx, "Tap to turn on", "#e0e0e0");
            break;
        }
        case "fan": {
            header(ctx, "Fan", model.on ? ACCENT : GREY);
            ctx.textAlign = "center";
            strongFitted(ctx, fan, 72, 78, "bold", 36, 18, 128, fanColor);
            if (model.on && !model.auto)
                shadowed(ctx, () => fanBars(ctx, 30, 90, 18, model.level, model.top, ACCENT, 84));
            footer(ctx, model.on ? "Tap for next speed" : "Purifier off", "#e0e0e0");
            break;
        }
        case "fan_up":
        case "fan_down": {
            const up = model.kind === "fan_up";
            header(ctx, up ? "Fan up" : "Fan down", model.on ? ACCENT : GREY);
            ctx.textAlign = "center";
            shadowed(ctx, () => chevron(ctx, 72, up ? 66 : 70, 18, up, "#ffffff"));
            footer(ctx, `Fan ${fan}`, fanColor === GREY ? "#e0e0e0" : fanColor);
            break;
        }
        case "info": {
            const [label, value, color, unit] = infoContent(model);
            header(ctx, label, color || GREY);
            ctx.textAlign = "center";
            strongFitted(ctx, value, 72, 84, "bold", 36, 16, 128, color);
            footer(ctx, unit || "Tap for next", "#e0e0e0");
            break;
        }
        default: {
            // toggle: Night, Monitoring, Auto
            const color = model.label === "Night" ? NIGHT : ACCENT;
            if (model.lit) ring(ctx, color);
            header(ctx, title, model.lit ? color : GREY);
            ctx.textAlign = "center";
            strongFitted(ctx, model.label, 72, 82, "bold", 28, 14, 128, "#ffffff");
            footer(ctx, model.lit ? "On · tap to turn off" : "Off · tap to turn on", model.lit ? color : "#e0e0e0");
        }
    }
    return canvas.toDataURL("image/png");
}
