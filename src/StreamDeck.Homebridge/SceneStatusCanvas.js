// Scene Status: draws the dial strip (200 x 100) and key (144 x 144). Transparent background
// and haloed text, like the TV Status strip. The plugin builds the model (SceneStatus.fs):
//   status   "set" | "busy" | "fail" | "warn" | "off" | "setup" | "sleep"
//   label    text of the status pill (SET, SETTING, FAILED...)
//   title    top line ("Scene" or the action's label)
//   name     scene name ("" for none)
//   sub      line under the name ("" for none), subTone "grey" | "blue" | "red"
//   saver    power cut: the orange energy saver line
//   bedroom  "on" | "off" | "" (not configured)
//   sleep    sleep mode on: a moon in the top corner
//   wake     "set": an alarm clock in the top corner; "unset" | "" nothing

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
    sleep: "#7d7aff",
};
const SUB = { grey: GREY, blue: "#409cff", red: "#ff6961" };

const SLEEP = "#7d7aff"; // system indigo, as the Sleep focus
const ALARM = "#ff9f0a"; // system orange, as the Clock app's alarms

/** Crescent moon (like SF Symbols moon.fill), filled; s is its height. */
function moon(ctx, cx, cy, s, color) {
    const r = s / 2;
    const c = document.createElement("canvas");
    c.width = c.height = Math.ceil(s) + 2;
    const g = c.getContext("2d");
    g.fillStyle = color;
    g.beginPath();
    g.arc(r + 1, r + 1, r, 0, Math.PI * 2);
    g.fill();
    g.globalCompositeOperation = "destination-out";
    g.beginPath();
    g.arc(r + 1 + r * 0.62, r + 1 - r * 0.42, r * 0.86, 0, Math.PI * 2);
    g.fill();
    ctx.drawImage(c, cx - r - 1, cy - r - 1);
}

/** Alarm clock (like SF Symbols alarm.fill): filled face, two bells, feet, dark hands. */
function alarmClock(ctx, cx, cy, s, color) {
    const r = s * 0.36;
    const fy = cy + s * 0.06;
    ctx.save();
    ctx.fillStyle = color;
    ctx.strokeStyle = color;
    ctx.lineCap = "round";
    // Bells.
    for (const side of [-1, 1]) {
        ctx.beginPath();
        ctx.arc(cx + side * r * 0.86, fy - r * 0.92, r * 0.42, 0, Math.PI * 2);
        ctx.fill();
    }
    // Feet.
    ctx.lineWidth = Math.max(1.4, s * 0.09);
    ctx.beginPath();
    ctx.moveTo(cx - r * 0.62, fy + r * 0.78);
    ctx.lineTo(cx - r * 0.95, fy + r * 1.12);
    ctx.moveTo(cx + r * 0.62, fy + r * 0.78);
    ctx.lineTo(cx + r * 0.95, fy + r * 1.12);
    ctx.stroke();
    // Face.
    ctx.beginPath();
    ctx.arc(cx, fy, r * 1.04, 0, Math.PI * 2);
    ctx.fill();
    // Hands.
    ctx.strokeStyle = "rgba(0,0,0,0.85)";
    ctx.lineWidth = Math.max(1.2, s * 0.075);
    ctx.beginPath();
    ctx.moveTo(cx, fy - r * 0.62);
    ctx.lineTo(cx, fy);
    ctx.lineTo(cx + r * 0.42, fy + r * 0.3);
    ctx.stroke();
    ctx.restore();
}

/**
 * The sleep and wake-up icons, right-aligned to x in the top corner (moon, then alarm).
 * Returns the width they take (0 for none).
 */
function cornerIcons(ctx, model, right, cy, s) {
    const icons = [];
    if (model.sleep) icons.push((x) => moon(ctx, x, cy, s * 0.86, SLEEP));
    if (model.wake === "set") icons.push((x) => alarmClock(ctx, x, cy, s, ALARM));
    if (icons.length === 0) return 0;
    const gap = s * 0.3;
    let x = right - s / 2;
    ctx.save();
    ctx.shadowColor = "rgba(0,0,0,0.85)";
    ctx.shadowBlur = 3;
    for (const draw of icons.reverse()) {
        draw(x);
        x -= s + gap;
    }
    ctx.restore();
    return icons.length * s + (icons.length - 1) * gap + 4;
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
    ctx.fillStyle = "rgba(0,0,0,0.65)";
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
    const text = lit ? "Bedroom on" : "Bedroom off";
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
    const iconsW = cornerIcons(ctx, model, 194 - pillW - (pillW ? 4 : 0), 14, 14);
    fittedText(ctx, model.title, 22, 19, "500", 12, 10, 166 - pillW - iconsW, "#d0d0d0");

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
    const iconsW = cornerIcons(ctx, model, 136, 20, 18);
    fittedText(ctx, model.title, 26, 25, "600", 15, 10, 110 - iconsW, "#d0d0d0");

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

// Scene Controller --------------------------------------------------------------------------
// One button of the controller. The plugin builds the model (SceneControl in SceneStatus.fs):
//   kind     "scene" | "movie" | "bedroom" | "reset" | "pick" | "setup"
//   title    top line (the action's label, or what the button does)
//   name     scene: its name (energy saver name during a power cut); pick: the scene picked
//   active   scene / movie: its switch is on
//   status   the shared scene status ("set", "busy", "fail"...), label its pill text
//   saver    power cut
//   bedroom  "on" | "off" | "" (lights; bedroom button)
//   locked   reset: the lock (executing) is on; isSet: the scene-set switch is on
//   index, count  pick: position in the scene list
//   hint     the line at the bottom ("Tap to set", "Sets in 2 s"...)

/** Text that reads on any wallpaper (keys are transparent): a dark outline and a soft shadow. */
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

/** Draws with a dark shadow, so a glyph reads on any wallpaper. */
function shadowed(ctx, draw) {
    ctx.save();
    ctx.shadowColor = "rgba(0,0,0,0.9)";
    ctx.shadowBlur = 6;
    draw();
    ctx.restore();
}

/** strongText shrunk from max to min size to fit, then cut with an ellipsis. */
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

function roundRect(ctx, x, y, w, h, r, fill, stroke) {
    ctx.beginPath();
    ctx.roundRect(x, y, w, h, r);
    if (fill) {
        ctx.fillStyle = fill;
        ctx.fill();
    }
    if (stroke) {
        ctx.lineWidth = 1.5;
        ctx.strokeStyle = stroke;
        ctx.stroke();
    }
}

/** Circular arrow (reset). */
function resetGlyph(ctx, cx, cy, r, color) {
    ctx.save();
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = Math.max(2, r * 0.22);
    ctx.lineCap = "round";
    ctx.beginPath();
    ctx.arc(cx, cy, r, Math.PI * 0.15, Math.PI * 1.75);
    ctx.stroke();
    // Arrow head at the end of the arc.
    const a = Math.PI * 1.75;
    const ex = cx + r * Math.cos(a);
    const ey = cy + r * Math.sin(a);
    ctx.beginPath();
    ctx.moveTo(ex + r * 0.55, ey - r * 0.05);
    ctx.lineTo(ex - r * 0.1, ey - r * 0.5);
    ctx.lineTo(ex - r * 0.05, ey + r * 0.45);
    ctx.closePath();
    ctx.fill();
    ctx.restore();
}

/** Page dots (pick): the current one white. */
function dots(ctx, cx, y, index, count) {
    const n = Math.min(count, 12);
    const gap = 9;
    const start = cx - ((n - 1) * gap) / 2;
    for (let i = 0; i < n; i++) {
        ctx.beginPath();
        ctx.arc(start + i * gap, y, i === index % n ? 3 : 2.2, 0, Math.PI * 2);
        ctx.fillStyle = i === index % n ? "#ffffff" : "rgba(255,255,255,0.3)";
        ctx.fill();
    }
}

function controlTone(model) {
    if (model.kind === "scene" || model.kind === "movie") return model.active ? TONE[model.status] || TONE.set : "#757575";
    if (model.kind === "reset") return model.locked ? TONE.fail : "#757575";
    if (model.kind === "bedroom") return model.bedroom === "on" ? "#ffd60a" : "#757575";
    return "#757575";
}

export function controlSignature(model) {
    return "control:" + JSON.stringify(model);
}

export function renderControlKey(model) {
    const [canvas, ctx] = newCanvas(144, 144);
    const tone = controlTone(model);
    const active = (model.kind === "scene" || model.kind === "movie") && model.active;
    // Transparent; the active scene gets a ring in its status colour.
    if (active) {
        ctx.save();
        ctx.shadowColor = "rgba(0,0,0,0.8)";
        ctx.shadowBlur = 4;
        ctx.lineWidth = 3;
        ctx.beginPath();
        ctx.roundRect(4, 4, 136, 136, 22);
        ctx.strokeStyle = tone;
        ctx.stroke();
        ctx.restore();
    }
    dot(ctx, 16, 20, tone, 5);
    const withBattery = model.saver && (model.kind === "scene" || model.kind === "movie");
    if (withBattery) battery(ctx, 120, 20, 14);
    const iconsW = cornerIcons(ctx, model, withBattery ? 114 : 136, 20, 18);
    strongFitted(ctx, model.title || "", 28, 25, "600", 15, 10, iconsW ? (withBattery ? 114 : 136) - iconsW - 30 : 98, "#ffffff");

    if (model.kind === "setup") {
        ctx.textAlign = "center";
        strongFitted(ctx, model.hint || "Set up scenes", 72, 80, "bold", 14, 9, 128, "#e0e0e0");
        return canvas.toDataURL("image/png");
    }

    if (model.kind === "bedroom") {
        const lit = model.bedroom === "on";
        shadowed(ctx, () => bulb(ctx, 50, 66, 44, lit));
        ctx.textAlign = "center";
        strongText(ctx, model.bedroom ? (lit ? "Bedroom off" : "Bedroom on") : "Not set up", 72, 112, `bold 15px ${FONT}`, lit ? "#ffffff" : "#e0e0e0");
        strongText(ctx, model.hint || "", 72, 130, `600 14px ${FONT}`, "#ffffff");
        return canvas.toDataURL("image/png");
    }

    if (model.kind === "reset") {
        shadowed(ctx, () => resetGlyph(ctx, 72, 64, 20, model.locked ? TONE.fail : "#ffffff"));
        ctx.textAlign = "center";
        strongText(ctx, model.locked ? "Locked" : model.isSet ? "Scene set" : "Clear", 72, 112, `bold 15px ${FONT}`, model.locked ? SUB.red : "#ffffff");
        strongText(ctx, model.hint || "", 72, 130, `600 14px ${FONT}`, "#ffffff");
        return canvas.toDataURL("image/png");
    }

    if (model.kind === "pick") {
        ctx.textAlign = "center";
        strongFitted(ctx, model.name || "—", 72, 76, "bold", 28, 13, 130, "#ffffff");
        dots(ctx, 72, 98, model.index || 0, model.count || 1);
        strongText(ctx, model.hint || "", 72, 128, `600 14px ${FONT}`, SUB.blue);
        return canvas.toDataURL("image/png");
    }

    // Scene or Movie Mode.
    ctx.textAlign = "center";
    strongFitted(ctx, model.name || "—", 72, 78, "bold", 28, 13, 130, "#ffffff");
    ctx.textAlign = "left";
    if (active && model.label) {
        ctx.font = `bold 14px ${FONT}`;
        const w = Math.ceil(ctx.measureText(model.label).width) + 17;
        statusPill(ctx, model.label, 72 - w / 2, 96, 14, tone, false);
    }
    ctx.textAlign = "center";
    strongText(ctx, model.hint || "", 72, 128, `600 14px ${FONT}`, "#ffffff");
    return canvas.toDataURL("image/png");
}

export function renderControlDial(model) {
    const [canvas, ctx] = newCanvas(200, 100);
    const tone = controlTone(model);
    const active = (model.kind === "scene" || model.kind === "movie") && model.active;
    dot(ctx, 12, 15, tone, 4);

    if (model.kind === "pick") {
        fittedText(ctx, model.title || "Pick a scene", 22, 19, "500", 12, 10, 120, "#d0d0d0");
        ctx.textAlign = "right";
        legibleText(ctx, `${(model.index || 0) + 1}/${model.count || 1}`, 194, 19, `600 11px ${FONT}`, GREY);
        ctx.textAlign = "left";
        fittedText(ctx, model.name || "—", 8, 52, "bold", 26, 14, 184, "#ffffff");
        legibleText(ctx, model.hint || "", 8, 74, `600 12px ${FONT}`, SUB.blue);
        dots(ctx, 100, 91, model.index || 0, model.count || 1);
        return canvas.toDataURL("image/png");
    }

    const pillW = active && model.label ? statusPill(ctx, model.label, 194, 6, 11, tone, true) : 0;
    const iconsW = cornerIcons(ctx, model, 194 - pillW - (pillW ? 4 : 0), 14, 14);
    fittedText(ctx, model.title || "", 22, 19, "500", 12, 10, 166 - pillW - iconsW, "#d0d0d0");

    if (model.kind === "setup") {
        fittedText(ctx, model.hint || "Set up scenes", 8, 58, "bold", 15, 10, 184, GREY);
        return canvas.toDataURL("image/png");
    }
    if (model.kind === "bedroom") {
        const lit = model.bedroom === "on";
        bulb(ctx, 8, 52, 34, lit);
        fittedText(ctx, model.bedroom ? (lit ? "Bedroom off" : "Bedroom on") : "Not set up", 50, 58, "bold", 22, 13, 142, lit ? "#ffffff" : GREY);
        legibleText(ctx, model.hint || "", 8, 90, `12px ${FONT}`, GREY);
        return canvas.toDataURL("image/png");
    }
    if (model.kind === "reset") {
        resetGlyph(ctx, 24, 50, 14, model.locked ? TONE.fail : "#d0d0d0");
        fittedText(ctx, model.locked ? "Locked" : model.isSet ? "Scene set" : "Clear", 50, 58, "bold", 22, 13, 142, model.locked ? SUB.red : "#ffffff");
        legibleText(ctx, model.hint || "", 8, 90, `12px ${FONT}`, GREY);
        return canvas.toDataURL("image/png");
    }

    fittedText(ctx, model.name || "—", 8, 52, "bold", 26, 14, 184, active ? "#ffffff" : "#cfcfcf");
    if (model.saver) {
        battery(ctx, 9, 68, 12);
        fittedText(ctx, "Power cut · energy saver", 24, 72, "600", 12, 10, 168, ORANGE);
    }
    legibleText(ctx, model.hint || "", 8, 92, `12px ${FONT}`, GREY);
    return canvas.toDataURL("image/png");
}
