// Draws a Smart Panel that has nothing to show yet (a key 144 x 144 or a dial strip 200 x 100).
// Everything else on a Smart Panel is drawn by the action it shows.

const FONT = "-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif";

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

function draw(width, height, title, text) {
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext("2d");
    ctx.beginPath();
    ctx.arc(16, 20, 5, 0, Math.PI * 2);
    ctx.fillStyle = "#9e9e9e";
    ctx.fill();
    ctx.textAlign = "left";
    strongText(ctx, title, 28, 25, `600 15px ${FONT}`, "#ffffff");
    ctx.textAlign = "center";
    const lines = String(text).split("\n");
    lines.forEach((line, i) =>
        strongText(ctx, line, width / 2, height / 2 + 8 + (i - (lines.length - 1) / 2) * 18, `600 14px ${FONT}`, "#e0e0e0"));
    return canvas.toDataURL("image/png");
}

export function renderKey(title, text) {
    return draw(144, 144, title, text);
}

export function renderDial(title, text) {
    return draw(200, 100, title, text);
}

/** The layout key (or dial strip): the layout in use, and that a press moves on. */
export function renderSwitch(name, isEncoder) {
    const width = isEncoder ? 200 : 144;
    const height = isEncoder ? 100 : 144;
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext("2d");
    ctx.beginPath();
    ctx.arc(16, 20, 5, 0, Math.PI * 2);
    ctx.fillStyle = "#64b5f6";
    ctx.fill();
    ctx.textAlign = "left";
    strongText(ctx, "Layout", 28, 25, `600 15px ${FONT}`, "#ffffff");
    ctx.textAlign = "center";
    let size = 26;
    for (; size > 13; size--) {
        ctx.font = `bold ${size}px ${FONT}`;
        if (ctx.measureText(name).width <= width - 16) break;
    }
    strongText(ctx, name, width / 2, height / 2 + 10, `bold ${size}px ${FONT}`, "#ffffff");
    strongText(ctx, isEncoder ? "Press to switch" : "Tap to switch", width / 2, height - 14, `600 14px ${FONT}`, "#e0e0e0");
    return canvas.toDataURL("image/png");
}
