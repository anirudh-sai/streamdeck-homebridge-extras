// Draws the TV Input dial strip (200 x 100) and keys (144 x 144) as PNG images.
// Transparent background and haloed text, like the Air Quality strip, so it reads
// on any strip background. The plugin builds the models; this file only draws.

const FONT = "-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif";
const ACCENT = "#2f7bf5";

/** Dial chip row geometry. The plugin maps taps with the same numbers (TvInputCanvas.fs). */
export const CHIP_LEFT = 6;
export const CHIP_WIDTH = 188;
const CHIP_TOP = 66;
const CHIP_HEIGHT = 26;
const CHIP_GAP = 4;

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

/** Text shrunk from max to min size to fit, then cut with an ellipsis if still too long. */
function fittedText(ctx, text, x, y, weight, max, min, maxWidth, color) {
    const size = fittingSize(ctx, text, weight, max, min, maxWidth);
    const font = `${weight} ${size}px ${FONT}`;
    ctx.font = font;
    legibleText(ctx, ellipsis(ctx, text, maxWidth), x, y, font, color);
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

/** Small round status light: green when the TV is on, grey when off. */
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

// Dial strip ---------------------------------------------------------------

/**
 * model: { title, on, headline, browsing, message, chips: [{ name, active, cursor }] }
 * headline: the current input, or the one under the cursor while browsing.
 * message: shown instead of the headline when set ("Pick a TV", "TV off"...).
 */
export function renderDial(model) {
    const [canvas, ctx] = newCanvas(200, 100);

    // Top row: status light and TV name, hint on the right while browsing.
    statusDot(ctx, 12, 15, model.on);
    ctx.textBaseline = "alphabetic";
    if (model.browsing) {
        ctx.textAlign = "right";
        legibleText(ctx, "Release to switch", 194, 19, `600 11px ${FONT}`, ACCENT);
        ctx.textAlign = "left";
        fittedText(ctx, model.title, 22, 19, "500", 12, 10, 84, "#d0d0d0");
    } else {
        fittedText(ctx, model.title, 22, 19, "500", 12, 10, 170, "#d0d0d0");
    }

    // Headline: the input name, large.
    if (model.message) {
        fittedText(ctx, model.message, 8, 50, "bold", 20, 13, 184, "#9e9e9e");
    } else {
        const color = model.browsing ? ACCENT : "#ffffff";
        fittedText(ctx, model.headline, 8, 50, "bold", 24, 14, 184, color);
    }

    // Chip row, one per input.
    const chips = model.chips || [];
    if (chips.length) {
        const width = (CHIP_WIDTH - CHIP_GAP * (chips.length - 1)) / chips.length;
        chips.forEach((chip, i) => {
            const x = CHIP_LEFT + i * (width + CHIP_GAP);
            ctx.save();
            if (!model.on) ctx.globalAlpha = 0.45;

            roundedPath(ctx, x, CHIP_TOP, width, CHIP_HEIGHT, 7);
            if (chip.active) {
                ctx.fillStyle = "#ffffff";
                ctx.fill();
            } else {
                ctx.fillStyle = "rgba(255,255,255,0.14)";
                ctx.fill();
            }
            if (chip.cursor) {
                ctx.lineWidth = 2.5;
                ctx.strokeStyle = ACCENT;
                roundedPath(ctx, x + 1, CHIP_TOP + 1, width - 2, CHIP_HEIGHT - 2, 6);
                ctx.stroke();
            }

            const color = chip.active ? "#000000" : chip.cursor ? "#ffffff" : "#d0d0d0";
            const weight = chip.active || chip.cursor ? "bold" : "600";
            const size = fittingSize(ctx, chip.name, weight, 12, 8, width - 4);
            ctx.font = `${weight} ${size}px ${FONT}`;
            ctx.fillStyle = color;
            ctx.textAlign = "center";
            ctx.fillText(ellipsis(ctx, chip.name, width - 4), x + width / 2, CHIP_TOP + CHIP_HEIGHT / 2 + size * 0.36);
            ctx.textAlign = "left";
            ctx.restore();
        });
    }

    return canvas.toDataURL("image/png");
}

// Key ----------------------------------------------------------------------

/**
 * model: { title, on, name, active, message, dots: [bool] }
 * A key for one input lights up (accent background) while that input is on.
 * A "next input" key shows the current input and a dot per input.
 */
export function renderKey(model) {
    const [canvas, ctx] = newCanvas(144, 144);

    if (model.active) {
        roundedPath(ctx, 4, 4, 136, 136, 22);
        ctx.fillStyle = ACCENT;
        ctx.fill();
    }

    statusDot(ctx, 16, 22, model.on);
    fittedText(ctx, model.title, 27, 27, "500", 15, 11, 108, model.active ? "#ffffff" : "#c8c8c8");

    ctx.textAlign = "center";
    if (model.message) {
        fittedText(ctx, model.message, 72, 82, "bold", 22, 14, 128, "#9e9e9e");
    } else {
        fittedText(ctx, model.name, 72, 84, "bold", 32, 15, 128, model.on ? "#ffffff" : "#bdbdbd");
    }

    const dots = model.dots || [];
    if (dots.length) {
        const spacing = Math.min(16, 120 / dots.length);
        const start = 72 - (spacing * (dots.length - 1)) / 2;
        dots.forEach((filled, i) => {
            ctx.beginPath();
            ctx.arc(start + i * spacing, 118, filled ? 4.5 : 3.5, 0, Math.PI * 2);
            ctx.fillStyle = filled ? "#ffffff" : "rgba(255,255,255,0.35)";
            ctx.fill();
        });
    } else if (model.active) {
        fittedText(ctx, "On screen", 72, 122, "600", 14, 10, 128, "#ffffff");
    }
    ctx.textAlign = "left";

    return canvas.toDataURL("image/png");
}
