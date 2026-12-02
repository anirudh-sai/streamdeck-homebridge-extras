// Draws the AC dial strip (200 x 100) and keys (144 x 144) as PNG images.
// Transparent background and haloed text, like the other strips. The plugin builds
// the models (Climate.fs / PluginAgent.fs); this file only draws.

const FONT = "-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif";
const GREY = "#9e9e9e";

/** Colour per operating mode. LG India names included (Diet Cool, Viraat). */
function modeColor(mode) {
    const m = (mode || "").toLowerCase();
    if (m.includes("viraat") || m.includes("jet")) return ACCENT_JET;
    if (m.includes("diet")) return "#66bb6a";
    if (m.includes("cool")) return "#4fc3f7";
    if (m.includes("dry")) return "#4dd0e1";
    if (m.includes("fan")) return "#b0bec5";
    if (m.includes("heat")) return "#ff8a65";
    if (m.includes("auto")) return "#aed581";
    return "#ffffff";
}

const ACCENT_JET = "#ffb74d";

/** Changes whenever the drawing would change. */
export function signature(model) {
    return JSON.stringify(model);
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

function fittingSize(ctx, text, weight, max, min, maxWidth) {
    for (let size = max; size > min; size--) {
        ctx.font = `${weight} ${size}px ${FONT}`;
        if (ctx.measureText(text).width <= maxWidth) return size;
    }
    return min;
}

function ellipsis(ctx, text, maxWidth) {
    if (ctx.measureText(text).width <= maxWidth) return text;
    let t = text;
    while (t.length > 1 && ctx.measureText(t + "…").width > maxWidth) t = t.slice(0, -1);
    return t + "…";
}

function fittedText(ctx, text, x, y, weight, max, min, maxWidth, color) {
    const size = fittingSize(ctx, text, weight, max, min, maxWidth);
    const font = `${weight} ${size}px ${FONT}`;
    ctx.font = font;
    legibleText(ctx, ellipsis(ctx, text, maxWidth), x, y, font, color);
    return size;
}

function roundedPath(ctx, x, y, w, h, r) {
    ctx.beginPath();
    if (ctx.roundRect) ctx.roundRect(x, y, w, h, r);
    else ctx.rect(x, y, w, h);
}

function newCanvas(width, height) {
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    return [canvas, canvas.getContext("2d")];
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

/**
 * Rising bars, filled up to the speed. When the speed is automatic there is no speed to
 * show: just "AUTO", in the mode's colour, where the bars would be.
 */
function fanBars(ctx, x, y, height, fan, color) {
    if (fan.auto) {
        ctx.textAlign = "left";
        legibleText(ctx, "AUTO", x, y + height, `bold ${Math.round(height * 1.0)}px ${FONT}`, color);
        return x + ctx.measureText("AUTO").width;
    }
    const count = Math.max(1, Math.min(7, Math.round(fan.max || 5)));
    const width = height * 0.32;
    const gap = height * 0.18;
    for (let i = 0; i < count; i++) {
        const h = height * (0.35 + (0.65 * (i + 1)) / count);
        const filled = fan.level != null && i < Math.round(fan.level);
        roundedPath(ctx, x + i * (width + gap), y + height - h, width, h, 2);
        ctx.fillStyle = filled ? color : "rgba(255,255,255,0.18)";
        ctx.fill();
    }
    return x + count * (width + gap);
}

/** Amber warning triangle with an exclamation mark. */
function warningGlyph(ctx, cx, cy, size) {
    ctx.save();
    ctx.fillStyle = "#ffb300";
    ctx.beginPath();
    ctx.moveTo(cx, cy - size * 0.55);
    ctx.lineTo(cx + size * 0.6, cy + size * 0.5);
    ctx.lineTo(cx - size * 0.6, cy + size * 0.5);
    ctx.closePath();
    ctx.lineJoin = "round";
    ctx.lineWidth = size * 0.12;
    ctx.strokeStyle = "#ffb300";
    ctx.stroke();
    ctx.fill();
    ctx.fillStyle = "#000000";
    ctx.fillRect(cx - size * 0.06, cy - size * 0.22, size * 0.12, size * 0.42);
    ctx.fillRect(cx - size * 0.06, cy + size * 0.27, size * 0.12, size * 0.12);
    ctx.restore();
}

/**
 * The main switch (smart plug) is off: the controls underneath are faded, and a dark
 * panel says so and how to fix it.
 */
function withMainOffOverlay(content, width, height, model, keySized) {
    const [canvas, ctx] = newCanvas(width, height);
    ctx.globalAlpha = 0.22;
    ctx.drawImage(content, 0, 0);
    ctx.globalAlpha = 1;

    const name = model.mainName || "Main switch";
    if (keySized) {
        roundedPath(ctx, 6, 6, 132, 132, 20);
        ctx.fillStyle = "rgba(0,0,0,0.55)";
        ctx.fill();
        warningGlyph(ctx, 72, 38, 34);
        ctx.textAlign = "center";
        fittedText(ctx, name, 72, 82, "bold", 20, 12, 126, "#ffffff");
        fittedText(ctx, "is off", 72, 104, "600", 17, 11, 126, "#ffffff");
        fittedText(ctx, "Press to turn on", 72, 128, "600", 14, 10, 126, "#ffb300");
    } else {
        roundedPath(ctx, 4, 14, 192, 72, 12);
        ctx.fillStyle = "rgba(0,0,0,0.6)";
        ctx.fill();
        warningGlyph(ctx, 30, 50, 30);
        ctx.textAlign = "left";
        fittedText(ctx, `${name} is off`, 54, 45, "bold", 17, 11, 138, "#ffffff");
        fittedText(ctx, "Press and turn right to turn on", 54, 66, "600", 13, 9, 138, "#ffb300");
    }
    ctx.textAlign = "left";
    return canvas.toDataURL("image/png");
}

/** "Turn off the AC?" over the faded strip. It stays until the strip is tapped or the dial turned right. */
function withConfirmOffOverlay(content) {
    const [canvas, ctx] = newCanvas(200, 100);
    ctx.globalAlpha = 0.22;
    ctx.drawImage(content, 0, 0);
    ctx.globalAlpha = 1;

    roundedPath(ctx, 4, 10, 192, 80, 12);
    ctx.fillStyle = "rgba(0,0,0,0.65)";
    ctx.fill();
    powerGlyph(ctx, 30, 52, 13, "#ef5350");
    ctx.textAlign = "left";
    fittedText(ctx, "Turn off the AC?", 54, 40, "bold", 17, 11, 140, "#ffffff");
    fittedText(ctx, "Tap to turn off", 54, 60, "600", 13, 10, 140, "#ef5350");
    fittedText(ctx, "Turn right to cancel", 54, 78, "600", 12, 9, 140, GREY);
    return canvas.toDataURL("image/png");
}

/** Small rounded label, lit (filled) when on. */
function chip(ctx, text, right, y, on, color) {
    ctx.font = `bold 10px ${FONT}`;
    const w = ctx.measureText(text).width + 10;
    const x = right - w;
    roundedPath(ctx, x, y, w, 16, 5);
    if (on) {
        ctx.fillStyle = color;
        ctx.fill();
    } else {
        ctx.fillStyle = "rgba(255,255,255,0.12)";
        ctx.fill();
    }
    ctx.fillStyle = on ? "#000000" : "#bdbdbd";
    ctx.textAlign = "left";
    ctx.fillText(text, x + 5, y + 12);
    return x - 4;
}

/** Light bulb outline at (cx, cy), r = bulb radius. */
function bulbGlyph(ctx, cx, cy, r, color) {
    ctx.save();
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = Math.max(1.2, r * 0.25);
    ctx.lineCap = "round";
    ctx.beginPath();
    ctx.arc(cx, cy - r * 0.25, r, Math.PI * 0.8, Math.PI * 2.2);
    ctx.lineTo(cx + r * 0.45, cy + r * 1.0);
    ctx.lineTo(cx - r * 0.45, cy + r * 1.0);
    ctx.closePath();
    ctx.stroke();
    ctx.fillRect(cx - r * 0.45, cy + r * 1.25, r * 0.9, r * 0.3);
    ctx.restore();
}

/** Chip with a bulb: the AC's display light. Lit (amber) when on. */
function bulbChip(ctx, right, y, on) {
    const w = 22;
    const x = right - w;
    roundedPath(ctx, x, y, w, 16, 5);
    ctx.fillStyle = on ? "#ffd54f" : "rgba(255,255,255,0.12)";
    ctx.fill();
    bulbGlyph(ctx, x + w / 2, y + 7, 3.6, on ? "#000000" : "#bdbdbd");
    return x - 4;
}

// Dial strip ---------------------------------------------------------------

/**
 * model: { title, on, mode, target, room, fan: { level, max, auto }, swing, swingLabel,
 *          jet, jetLabel, adjusting, message }
 * target / room are display strings ("24°") or null. swing / jet are true, false or null
 * (null: the AC does not have it).
 */
export function renderDial(model) {
    const canvas = drawDial(model);
    if (model.mainOff) return withMainOffOverlay(canvas, 200, 100, model, false);
    if (model.confirmOff) return withConfirmOffOverlay(canvas);
    return canvas.toDataURL("image/png");
}

function drawDial(model) {
    const [canvas, ctx] = newCanvas(200, 100);
    const color = modeColor(model.mode);

    // Top row: power light and name; mode on the right.
    statusDot(ctx, 12, 15, model.on);
    ctx.textAlign = "right";
    const modeText = model.message ? "" : model.on ? model.mode : model.starting ? "Turning on…" : "Off";
    const modeInk = model.on ? color : model.starting ? "#ffb300" : GREY;
    if (modeText) legibleText(ctx, modeText, 194, 20, `bold 13px ${FONT}`, modeInk);
    ctx.font = `bold 13px ${FONT}`;
    const modeWidth = modeText ? ctx.measureText(modeText).width + 8 : 0;
    ctx.textAlign = "left";
    fittedText(ctx, model.title, 22, 19, "500", 12, 10, 172 - modeWidth, "#d0d0d0");

    if (model.message) {
        fittedText(ctx, model.message, 8, 58, "bold", 20, 13, 184, GREY);
        return canvas;
    }

    // Set temperature, large. Accent while being turned.
    const targetColor = model.adjusting ? color : model.on ? "#ffffff" : "#8a8a8a";
    fittedText(ctx, model.target || "--", 8, 66, "bold", 40, 24, 100, targetColor);

    // Room temperature on the right.
    ctx.textAlign = "right";
    legibleText(ctx, "Room", 194, 40, `600 11px ${FONT}`, GREY);
    legibleText(ctx, model.room || "--", 194, 62, `bold 19px ${FONT}`, "#e0e0e0");
    ctx.textAlign = "left";

    // Bottom row: fan speed, then swing and jet chips on the right.
    ctx.save();
    if (!model.on) ctx.globalAlpha = 0.5;
    if (model.fan) fanBars(ctx, 8, 78, 14, model.fan, color);
    // Viraat is shown as the mode (top right), so it has no chip. The bulb is the AC's
    // display light (the "Split AC" Lightbulb).
    let right = 194;
    if (model.light != null) right = bulbChip(ctx, right, 77, model.light);
    if (model.swing != null) right = chip(ctx, model.swingLabel, right, 77, model.swing, color);
    ctx.restore();

    return canvas;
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
    ctx.lineTo(cx, cy - r * 0.15);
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

/**
 * model: { kind, title, on, lit, mode, target, room, fan, label, message }
 * kind: power | temp_up | temp_down | fan | toggle (swing, jet, light, mode switch).
 * lit: the key's own thing is on (AC on, swing on, this mode active...).
 */
export function renderKey(model) {
    const canvas = drawKey(model);
    return model.mainOff ? withMainOffOverlay(canvas, 144, 144, model, true) : canvas.toDataURL("image/png");
}

function drawKey(model) {
    const [canvas, ctx] = newCanvas(144, 144);
    const color = model.kind === "toggle" && model.label && /viraat|jet/i.test(model.label) ? ACCENT_JET : modeColor(model.mode);

    if (model.lit) {
        roundedPath(ctx, 4, 4, 136, 136, 22);
        ctx.fillStyle = model.kind === "toggle" ? color : "rgba(255,255,255,0.10)";
        ctx.fill();
    }
    const ink = model.lit && model.kind === "toggle" ? "#000000" : "#ffffff";
    const sub = model.lit && model.kind === "toggle" ? "rgba(0,0,0,0.7)" : "#bdbdbd";

    // Top row: power light and name.
    statusDot(ctx, 16, 22, model.on);
    fittedText(ctx, model.title, 27, 27, "500", 15, 11, 108, sub);

    ctx.textAlign = "center";
    if (model.message) {
        fittedText(ctx, model.message, 72, 84, "bold", 22, 13, 128, GREY);
        ctx.textAlign = "left";
        return canvas;
    }

    switch (model.kind) {
        case "power": {
            powerGlyph(ctx, 34, 70, 14, model.on ? color : GREY);
            ctx.textAlign = "left";
            fittedText(ctx, model.on ? model.target || "--" : "Off", 58, 82, "bold", 36, 20, 80, model.on ? "#ffffff" : GREY);
            ctx.textAlign = "center";
            const line = model.on ? `${model.mode} · Room ${model.room || "--"}` : `Room ${model.room || "--"}`;
            fittedText(ctx, line, 72, 122, "600", 15, 10, 128, model.on ? color : GREY);
            break;
        }
        case "temp_up":
        case "temp_down": {
            chevron(ctx, 72, 62, 22, model.kind === "temp_up", model.on ? color : "#d0d0d0");
            fittedText(ctx, model.target || "--", 72, 118, "bold", 28, 16, 128, "#ffffff");
            break;
        }
        case "fan": {
            const fan = model.fan || { level: null, max: 5, auto: false };
            const fanColor = model.on ? color : "#d0d0d0";
            if (fan.auto) {
                // Automatic: no speed to show, just AUTO.
                fittedText(ctx, "AUTO", 72, 96, "bold", 38, 20, 128, fanColor);
            } else {
                ctx.textAlign = "left";
                const width = Math.round(fan.max || 5) * (34 * 0.5);
                fanBars(ctx, 72 - width / 2, 46, 34, fan, fanColor);
                ctx.textAlign = "center";
                const text = fan.level != null ? `Speed ${Math.round(fan.level)}` : "--";
                fittedText(ctx, text, 72, 118, "bold", 22, 14, 128, "#ffffff");
            }
            break;
        }
        default: {
            fittedText(ctx, model.label || "", 72, 82, "bold", 28, 13, 128, ink);
            fittedText(ctx, model.lit ? "On" : "Off", 72, 116, "600", 17, 12, 128, sub);
            break;
        }
    }
    ctx.textAlign = "left";
    return canvas;
}
