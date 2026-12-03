// Scene Status: draws the dial strip (200 x 100) and key (144 x 144). Transparent background
// and haloed text, like the TV Status strip. The plugin builds the model (SceneStatus.fs):
//   status   "set" | "busy" | "fail" | "warn" | "off" | "setup"
//   label    text of the status pill (SET, SETTING, FAILED...)
//   title    top line ("Scene" or the action's label)
//   name     scene name ("" for none)
//   sub      line under the name ("" for none), subTone "grey" | "blue" | "red"
//   saver    power cut: the orange energy saver line
//   bedroom  "on" | "off" | "" (not configured)

const FONT = "-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif";
const GREY = "#9e9e9e";
const ORANGE = "#ff9f0a";

/** Status colours: dot and pill text; the pill is the same colour, faint. */
const TONE = {
    set: "#34c759",
    busy: "#0a84ff",
    fail: "#ff453a",
    warn: "#ffcc00",
    off: "#757575",
    setup: "#757575",
};
const SUB = { grey: GREY, blue: "#409cff", red: "#ff6961" };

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

function dot(ctx, x, y, color, r) {
    ctx.beginPath();
    ctx.arc(x, y, r + 1, 0, Math.PI * 2);
    ctx.fillStyle = "rgba(0,0,0,0.35)";
    ctx.fill();
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    ctx.fillStyle = color;
    ctx.fill();
}

/** A faint pill with the status in its colour. Returns its width. */
function statusPill(ctx, text, x, y, size, color, alignRight) {
    ctx.font = `bold ${size}px ${FONT}`;
    const h = Math.round(size * 1.7);
    const w = Math.ceil(ctx.measureText(text).width) + Math.round(size * 1.2);
    const left = alignRight ? x - w : x;
    const r = h / 2;
    ctx.beginPath();
    ctx.arc(left + r, y + r, r, Math.PI / 2, (3 * Math.PI) / 2);
    ctx.arc(left + w - r, y + r, r, (3 * Math.PI) / 2, Math.PI / 2);
    ctx.closePath();
    ctx.fillStyle = "rgba(0,0,0,0.45)";
    ctx.fill();
    ctx.fillStyle = color + "38";
    ctx.fill();
    ctx.fillStyle = color;
    ctx.textBaseline = "middle";
    ctx.fillText(text, left + w / 2 - ctx.measureText(text).width / 2, y + r + 0.5);
    ctx.textBaseline = "alphabetic";
    return w;
}

/** Light bulb: filled yellow when lit, grey outline when off. */
function bulb(ctx, x, cy, s, lit) {
    const color = lit ? "#ffd60a" : GREY;
    ctx.save();
    ctx.lineWidth = Math.max(1.2, s * 0.09);
    ctx.lineCap = "round";
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(x + s / 2, cy - s * 0.12, s * 0.33, Math.PI * 0.78, Math.PI * 2.22);
    ctx.lineTo(x + s * 0.63, cy + s * 0.26);
    ctx.lineTo(x + s * 0.37, cy + s * 0.26);
    ctx.closePath();
    if (lit) ctx.fill();
    else ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(x + s * 0.38, cy + s * 0.41);
    ctx.lineTo(x + s * 0.62, cy + s * 0.41);
    ctx.stroke();
    ctx.restore();
}

/** Low-power battery: orange body and terminal. */
function battery(ctx, x, cy, s) {
    ctx.save();
    ctx.fillStyle = ORANGE;
    const w = s * 0.82;
    const h = s * 0.5;
    ctx.beginPath();
    ctx.roundRect(x, cy - h / 2, w, h, s * 0.14);
    ctx.fill();
    ctx.fillRect(x + w + s * 0.04, cy - h * 0.22, s * 0.1, h * 0.44);
    ctx.restore();
}

function bedroomLine(ctx, model, x, y, size, long) {
    if (!model.bedroom) return;
    const lit = model.bedroom === "on";
    bulb(ctx, x - 2, y - size * 0.36, size + 2, lit);
    const text = long ? (lit ? "Bedroom lights on" : "Bedroom lights off") : lit ? "Bedroom on" : "Bedroom off";
    legibleText(ctx, text, x + size + 3, y, `${size}px ${FONT}`, lit ? "#e0e0e0" : GREY);
}

/** The line under the name: a status message, else the power cut, else the grey note. */
function subLine(ctx, model, x, y, size, maxWidth, long) {
    const urgent = model.sub && model.subTone !== "grey";
    if (urgent) {
        fittedText(ctx, model.sub, x, y, "500", size, size - 2, maxWidth, SUB[model.subTone]);
    } else if (model.saver) {
        battery(ctx, x + 1, y - size * 0.36, size);
        fittedText(ctx, long ? "Power cut · energy saver" : "Power cut", x + size + 4, y, "600", size, size - 2, maxWidth - size - 4, ORANGE);
    } else if (model.sub) {
        fittedText(ctx, model.sub, x, y, "normal", size, size - 2, maxWidth, GREY);
    }
}

export function renderDial(model) {
    const [canvas, ctx] = newCanvas(200, 100);
    const tone = TONE[model.status] || TONE.off;
    dot(ctx, 12, 15, tone, 4);
    const pillW = model.label ? statusPill(ctx, model.label, 194, 6, 11, tone, true) : 0;
    fittedText(ctx, model.title, 22, 19, "500", 12, 10, 166 - pillW, "#d0d0d0");

    if (model.status === "setup") {
        fittedText(ctx, model.sub, 8, 58, "bold", 15, 10, 184, GREY);
        return canvas.toDataURL("image/png");
    }

    const named = !!model.name;
    fittedText(ctx, named ? model.name : "None", 8, 50, "bold", 26, 16, 184, named && model.status !== "off" ? "#ffffff" : GREY);
    subLine(ctx, model, 8, 68, 12, 184, true);
    bedroomLine(ctx, model, 8, 91, 13, true);
    return canvas.toDataURL("image/png");
}

export function renderKey(model) {
    const [canvas, ctx] = newCanvas(144, 144);
    const tone = TONE[model.status] || TONE.off;
    dot(ctx, 14, 20, tone, 5);
    fittedText(ctx, model.title, 26, 25, "600", 15, 10, 110, "#d0d0d0");

    if (model.status === "setup") {
        ctx.textAlign = "center";
        fittedText(ctx, model.sub, 72, 80, "bold", 14, 9, 132, GREY);
        return canvas.toDataURL("image/png");
    }

    const named = !!model.name;
    fittedText(ctx, named ? model.name : "None", 8, 60, "bold", 24, 13, 130, named && model.status !== "off" ? "#ffffff" : GREY);
    // A key has room for one short line: the power cut, else nothing (the pill says the rest).
    if (model.saver) subLine(ctx, { saver: true }, 8, 80, 12, 130, false);
    if (model.label) statusPill(ctx, model.label, 8, 92, 11, tone, false);
    bedroomLine(ctx, model, 8, 133, 13, false);
    return canvas.toDataURL("image/png");
}
