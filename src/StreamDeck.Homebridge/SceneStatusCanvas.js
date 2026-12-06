// Scene Status: draws the dial strip (200 x 100) and key (144 x 144). Transparent background
// and haloed text, like the TV Status strip. The plugin builds the model (SceneStatus.fs):
//   status   "set" | "busy" | "fail" | "warn" | "off" | "setup" | "sleep"
//   label    text of the status pill (SET, SETTING, FAILED...)
//   title    top line ("Scene" or the action's label)
//   name     scene name ("" for none)
//   sub      line under the name ("" for none), subTone "grey" | "blue" | "red"
//   saver    power cut: the orange energy saver line
//   bedroom  "on" | "off" | "" (not configured)
//   sleep    sleep mode on: a bed in the top corner
//   wake     "set": a sunrise in the top corner; "unset" | "" nothing
//   wfh      Work from Home on: a briefcase in the top corner
//   glow     the album glow switch on: music notes in the top corner
//   monitor  "on": a monitor in the top corner; "off" | "" nothing (as Work from Home)
//   autoOn   "on" | "off" | "" (not configured): an AUTO ON chip, green or red
//   daypart  "day" | "night" | "": a DAY / NIGHT chip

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

// Home state icons, drawn like the iOS Focus symbols (bed, sunrise, briefcase) and a lock.
const SLEEP = "#5ad8cc"; // teal, as the Sleep focus
const WAKE = "#ff9f0a"; // orange, as Wake Up
const WFH = "#ffcc00"; // yellow
const MONITOR = "#0a84ff"; // blue
const MONITOR_OFF = "#8e8e93"; // system grey
const MOVIE = "#ffd60a"; // yellow
const GLOW = "#bf5af2"; // purple, as the album glow control
const AUTO_ON = "#34c759";
const AUTO_OFF = "#ff453a";
const DAY = "#ffd60a";
const NIGHT = "#7d7aff";

function rounded(ctx, x, y, w, h, r) {
    ctx.beginPath();
    ctx.roundRect(x, y, w, h, r);
    ctx.fill();
}

/** Double bed, front view (bed.double.fill): two pillows on a mattress, short legs. */
/** Music notes (two beamed eighth notes): the album glow. */
function notesGlyph(ctx, cx, cy, s, color) {
    const x = cx - s / 2;
    const y = cy - s / 2;
    ctx.save();
    ctx.fillStyle = color;
    // Beam across the stems' tops, rising to the right.
    ctx.beginPath();
    ctx.moveTo(x + s * 0.3, y + s * 0.12);
    ctx.lineTo(x + s * 0.92, y + s * 0.02);
    ctx.lineTo(x + s * 0.92, y + s * 0.2);
    ctx.lineTo(x + s * 0.3, y + s * 0.3);
    ctx.closePath();
    ctx.fill();
    // Stems.
    ctx.fillRect(x + s * 0.3, y + s * 0.14, s * 0.1, s * 0.62);
    ctx.fillRect(x + s * 0.82, y + s * 0.04, s * 0.1, s * 0.62);
    // Heads, tilted.
    for (const [hx, hy] of [[x + s * 0.2, y + s * 0.8], [x + s * 0.72, y + s * 0.7]]) {
        ctx.beginPath();
        ctx.ellipse(hx, hy, s * 0.2, s * 0.14, -0.4, 0, Math.PI * 2);
        ctx.fill();
    }
    ctx.restore();
}

function bedGlyph(ctx, cx, cy, s, color) {
    const x = cx - s / 2;
    const y = cy - s / 2;
    ctx.fillStyle = color;
    // Headboard behind the pillows.
    rounded(ctx, x + s * 0.06, y + s * 0.16, s * 0.88, s * 0.42, s * 0.1);
    // Mattress.
    rounded(ctx, x, y + s * 0.5, s, s * 0.3, s * 0.08);
    // Legs.
    ctx.fillRect(x + s * 0.02, y + s * 0.78, s * 0.12, s * 0.12);
    ctx.fillRect(x + s * 0.86, y + s * 0.78, s * 0.12, s * 0.12);
    // Pillows: cut out of the headboard.
    ctx.save();
    ctx.globalCompositeOperation = "destination-out";
    rounded(ctx, x + s * 0.14, y + s * 0.26, s * 0.32, s * 0.2, s * 0.06);
    rounded(ctx, x + s * 0.54, y + s * 0.26, s * 0.32, s * 0.2, s * 0.06);
    ctx.restore();
}

/** Sunrise (sunrise.fill): half sun on the horizon, rays, an arrow up. */
function sunriseGlyph(ctx, cx, cy, s, color) {
    const x = cx - s / 2;
    const y = cy - s / 2;
    const hz = y + s * 0.78;
    ctx.save();
    ctx.fillStyle = color;
    ctx.strokeStyle = color;
    ctx.lineCap = "round";
    ctx.lineWidth = Math.max(1.3, s * 0.08);
    // Half sun.
    ctx.beginPath();
    ctx.arc(cx, hz - s * 0.02, s * 0.24, Math.PI, 0);
    ctx.closePath();
    ctx.fill();
    // Horizon.
    ctx.beginPath();
    ctx.moveTo(x + s * 0.02, hz + s * 0.12);
    ctx.lineTo(x + s * 0.98, hz + s * 0.12);
    ctx.stroke();
    // Rays.
    ctx.beginPath();
    ctx.moveTo(x + s * 0.02, hz - s * 0.02);
    ctx.lineTo(x + s * 0.14, hz - s * 0.02);
    ctx.moveTo(x + s * 0.86, hz - s * 0.02);
    ctx.lineTo(x + s * 0.98, hz - s * 0.02);
    ctx.moveTo(x + s * 0.17, hz - s * 0.33);
    ctx.lineTo(x + s * 0.24, hz - s * 0.26);
    ctx.moveTo(x + s * 0.83, hz - s * 0.33);
    ctx.lineTo(x + s * 0.76, hz - s * 0.26);
    ctx.stroke();
    // Arrow up.
    ctx.beginPath();
    ctx.moveTo(cx, y + s * 0.38);
    ctx.lineTo(cx, y + s * 0.02);
    ctx.moveTo(cx - s * 0.13, y + s * 0.15);
    ctx.lineTo(cx, y + s * 0.02);
    ctx.lineTo(cx + s * 0.13, y + s * 0.15);
    ctx.stroke();
    ctx.restore();
}

/** Briefcase (briefcase.fill): body, handle, a band with a clasp. */
function briefcaseGlyph(ctx, cx, cy, s, color) {
    const x = cx - s / 2;
    const y = cy - s / 2;
    ctx.save();
    ctx.fillStyle = color;
    ctx.strokeStyle = color;
    ctx.lineWidth = Math.max(1.3, s * 0.09);
    // Handle.
    ctx.beginPath();
    ctx.roundRect(x + s * 0.34, y + s * 0.1, s * 0.32, s * 0.2, s * 0.06);
    ctx.stroke();
    // Body.
    rounded(ctx, x, y + s * 0.26, s, s * 0.64, s * 0.14);
    // Band and clasp, cut out.
    ctx.globalCompositeOperation = "destination-out";
    ctx.fillRect(x, y + s * 0.52, s, s * 0.07);
    rounded(ctx, cx - s * 0.1, y + s * 0.46, s * 0.2, s * 0.19, s * 0.04);
    ctx.globalCompositeOperation = "source-over";
    rounded(ctx, cx - s * 0.05, y + s * 0.5, s * 0.1, s * 0.11, s * 0.02);
    ctx.restore();
}

/**
 * Monitor (display): a rounded screen on a short stand and foot. Off (monitor priority off):
 * grey, with a slash cut through it, like the iOS ".slash" symbols.
 */
function monitorGlyph(ctx, cx, cy, s, color, slashed) {
    const x = cx - s / 2;
    const y = cy - s / 2;
    ctx.save();
    ctx.fillStyle = color;
    ctx.strokeStyle = color;
    // Screen, with its face cut out to leave a bezel.
    rounded(ctx, x, y + s * 0.1, s, s * 0.62, s * 0.1);
    ctx.globalCompositeOperation = "destination-out";
    rounded(ctx, x + s * 0.1, y + s * 0.19, s * 0.8, s * 0.44, s * 0.04);
    ctx.globalCompositeOperation = "source-over";
    // Stand and foot.
    ctx.fillRect(cx - s * 0.06, y + s * 0.72, s * 0.12, s * 0.12);
    rounded(ctx, cx - s * 0.24, y + s * 0.82, s * 0.48, s * 0.08, s * 0.04);
    if (slashed) {
        const w = Math.max(1.4, s * 0.1);
        ctx.lineCap = "round";
        // A gap around the slash, then the slash.
        ctx.globalCompositeOperation = "destination-out";
        ctx.lineWidth = w * 2.6;
        ctx.beginPath();
        ctx.moveTo(x + s * 0.06, y + s * 0.04);
        ctx.lineTo(x + s * 0.94, y + s * 0.96);
        ctx.stroke();
        ctx.globalCompositeOperation = "source-over";
        ctx.lineWidth = w;
        ctx.beginPath();
        ctx.moveTo(x + s * 0.06, y + s * 0.04);
        ctx.lineTo(x + s * 0.94, y + s * 0.96);
        ctx.stroke();
    }
    ctx.restore();
}

/**
 * Clapperboard (film clapper): an outlined board with a striped band on top, and the striped
 * clapper stick raised at an angle above it, hinged at the left.
 */
function clapperGlyph(ctx, cx, cy, s, color) {
    const x = cx - s / 2;
    const y = cy - s / 2;
    const w = Math.max(1.3, s * 0.09);
    // A striped band: filled, with slanted gaps cut out.
    const band = (bx, by, bw, bh) => {
        rounded(ctx, bx, by, bw, bh, bh * 0.25);
        ctx.globalCompositeOperation = "destination-out";
        const gap = bw * 0.14;
        const edge = w * 0.75;
        for (let i = 0; i < 3; i++) {
            const gx = bx + bw * (0.16 + i * 0.27);
            ctx.beginPath();
            ctx.moveTo(gx + bh * 0.5, by + edge);
            ctx.lineTo(gx + bh * 0.5 + gap, by + edge);
            ctx.lineTo(gx + gap - bh * 0.1, by + bh - edge);
            ctx.lineTo(gx - bh * 0.1, by + bh - edge);
            ctx.closePath();
            ctx.fill();
        }
        ctx.globalCompositeOperation = "source-over";
    };
    ctx.save();
    ctx.fillStyle = color;
    ctx.strokeStyle = color;
    ctx.lineWidth = w;
    ctx.lineJoin = "round";
    // The board: an outline under its striped band.
    ctx.beginPath();
    ctx.roundRect(x + s * 0.08 + w / 2, y + s * 0.42, s * 0.84 - w, s * 0.5, s * 0.08);
    ctx.stroke();
    band(x + s * 0.08, y + s * 0.42, s * 0.84, s * 0.24);
    // The clapper stick, raised about 14 degrees from the hinge at the left.
    ctx.translate(x + s * 0.08, y + s * 0.4);
    ctx.rotate(-0.25);
    band(0, -s * 0.24, s * 0.86, s * 0.24);
    ctx.restore();
}

/**
 * The home state icons in the top corner, right-aligned to right: Work from Home, Wake-up set,
 * Sleep. Each icon is drawn on its own canvas (cut-outs stay inside it). Returns the width
 * they take (0 for none).
 */
function cornerIcons(ctx, model, right, cy, s) {
    const icons = [];
    if (model.movie) icons.push((g, c) => clapperGlyph(g, c, c, s, MOVIE));
    if (model.glow) icons.push((g, c) => notesGlyph(g, c, c, s, GLOW));
    if (model.monitor === "on") icons.push((g, c) => monitorGlyph(g, c, c, s, MONITOR, false));
    if (model.wfh) icons.push((g, c) => briefcaseGlyph(g, c, c, s, WFH));
    if (model.wake === "set") icons.push((g, c) => sunriseGlyph(g, c, c, s, WAKE));
    if (model.sleep) icons.push((g, c) => bedGlyph(g, c, c, s, SLEEP));
    if (icons.length === 0) return 0;
    const gap = s * 0.3;
    const size = Math.ceil(s) + 4;
    let x = right - s / 2;
    ctx.save();
    ctx.shadowColor = "rgba(0,0,0,0.85)";
    ctx.shadowBlur = 3;
    for (const draw of icons.reverse()) {
        const c = document.createElement("canvas");
        c.width = c.height = size;
        draw(c.getContext("2d"), size / 2);
        ctx.drawImage(c, x - size / 2, cy - size / 2);
        x -= s + gap;
    }
    ctx.restore();
    return icons.length * s + (icons.length - 1) * gap + 4;
}

/** Keys: smaller icons when three or more share the corner. */
function keyIconSize(model) {
    const n = [model.movie, model.glow, model.monitor === "on", model.wfh, model.wake === "set", model.sleep].filter(Boolean).length;
    return n >= 6 ? 9 : n >= 5 ? 11 : n >= 4 ? 13 : n >= 3 ? 15 : 18;
}

/** The home chips, like the TV's SDR / HGIG ones: AUTO ON (green on, red off), DAY / NIGHT. */
function homeChips(model) {
    const chips = [];
    if (model.autoOn === "on") chips.push({ text: "AUTO ON", color: AUTO_ON });
    if (model.autoOn === "off") chips.push({ text: "AUTO ON", color: AUTO_OFF });
    if (model.daypart === "day") chips.push({ text: "DAY", color: DAY });
    if (model.daypart === "night") chips.push({ text: "NIGHT", color: NIGHT });
    return chips;
}

/**
 * One row of chips, all the same size (shrunk from size until they fit maxWidth), centred
 * on cy. align "left": from x; "right": ending at x; "center": centred on x.
 */
function chipRow(ctx, chips, x, cy, maxWidth, size, align) {
    if (chips.length === 0) return;
    const gap = 4;
    let fit = size;
    let total = 0;
    for (; fit >= 8; fit--) {
        ctx.font = `bold ${fit}px ${FONT}`;
        total = chips.reduce((sum, c) => sum + Math.ceil(ctx.measureText(c.text).width) + Math.round(fit * 1.2), 0) + gap * (chips.length - 1);
        if (total <= maxWidth || fit === 8) break;
    }
    let left = align === "right" ? x - total : align === "center" ? x - total / 2 : x;
    const top = cy - Math.round(fit * 1.7) / 2;
    for (const c of chips) left += statusPill(ctx, c.text, left, top, fit, c.color, false) + gap;
}

/** The width of the bedroom line (0 when not shown). */
function bedroomWidth(ctx, model, size) {
    if (!model.bedroom) return 0;
    ctx.font = `${size}px ${FONT}`;
    return size + 3 + ctx.measureText(model.bedroom === "on" ? "Bedroom on" : "Bedroom off").width;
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
    const bw = bedroomWidth(ctx, model, 13);
    chipRow(ctx, homeChips(model), 194, 87, 186 - (bw ? bw + 8 : 0), 10, "right");
    return canvas.toDataURL("image/png");
}

export function renderKey(model) {
    const [canvas, ctx] = newCanvas(144, 144);
    const tone = TONE[model.status] || TONE.off;
    dot(ctx, 14, 20, tone, 5);
    const iconsW = cornerIcons(ctx, model, 136, 20, keyIconSize(model));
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
    const chips = homeChips(model);
    if (model.label) chips.unshift({ text: model.label, color: tone });
    chipRow(ctx, chips, 8, 101, 128, 11, "left");
    bedroomLine(ctx, model, 8, 133, 13, false);
    return canvas.toDataURL("image/png");
}

// Scene Controller --------------------------------------------------------------------------
// One button of the controller. The plugin builds the model (SceneControl in SceneStatus.fs):
//   kind     "scene" | "movie" | "bedroom" | "album" | "reset" | "pick" | "setup"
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

const ALBUM_TONE = "#bf5af2";

function controlTone(model) {
    if (model.kind === "scene" || model.kind === "movie") return model.active ? TONE[model.status] || TONE.set : "#757575";
    if (model.kind === "reset") return model.locked ? TONE.fail : "#757575";
    if (model.kind === "bedroom") return model.bedroom === "on" ? "#ffd60a" : "#757575";
    if (model.kind === "album") return model.album === "on" ? ALBUM_TONE : "#757575";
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
    const iconsW = cornerIcons(ctx, model, withBattery ? 114 : 136, 20, keyIconSize(model));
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

    if (model.kind === "album") {
        const lit = model.album === "on";
        shadowed(ctx, () => bulb(ctx, 50, 66, 44, lit));
        ctx.textAlign = "center";
        strongText(ctx, model.album ? (lit ? "Glow off" : "Glow on") : "Not set up", 72, 112, `bold 15px ${FONT}`, lit ? "#ffffff" : "#e0e0e0");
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
    {
        const chips = homeChips(model);
        if (active && model.label) chips.unshift({ text: model.label, color: tone });
        chipRow(ctx, chips, 72, 108, 132, 13, "center");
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
    if (model.kind === "album") {
        const lit = model.album === "on";
        bulb(ctx, 8, 52, 34, lit);
        fittedText(ctx, model.album ? (lit ? "Glow off" : "Glow on") : "Not set up", 50, 58, "bold", 22, 13, 142, lit ? "#ffffff" : GREY);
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
    ctx.font = `12px ${FONT}`;
    const hw = model.hint ? ctx.measureText(model.hint).width + 8 : 0;
    chipRow(ctx, homeChips(model), 194, 87, 186 - hw, 10, "right");
    return canvas.toDataURL("image/png");
}
