// Draws the Air Quality dial strip (200 x 100) as one image.
// Layout text items cannot have outlines or shadows, so the strip is drawn on a canvas:
// every piece of text gets a dark outline and halo, so it reads on any strip background.

const FONT = "-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif";

/** Draws text with a dark outline and soft shadow, then the fill on top. */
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

/** Largest font size from max down to min (bold) at which text fits maxWidth. */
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

/** One PM column: label, then the value (coloured) with its unit right after it. */
function drawColumn(ctx, x, label, value, color, unit) {
    legibleText(ctx, label, x, 55, `600 16px ${FONT}`, "#ececec");
    legibleText(ctx, value, x, 90, `bold 30px ${FONT}`, color);
    if (unit) {
        ctx.font = `bold 30px ${FONT}`;
        const after = x + ctx.measureText(value).width + 4;
        legibleText(ctx, unit, after, 90, `600 15px ${FONT}`, "#dcdcdc");
    }
}

/**
 * Air Quality strip as a PNG data URL.
 * s: { title, rating, ratingColor, pm25, pm25Color, pm10, pm10Color, unit }
 * Values are display text ("12" or "--"); an empty unit is not drawn.
 */
export function renderAirQuality(s) {
    const canvas = document.createElement("canvas");
    canvas.width = 200;
    canvas.height = 100;
    const ctx = canvas.getContext("2d");

    // Sensor name, top right.
    ctx.font = `500 11px ${FONT}`;
    const title = ellipsis(ctx, s.title || "", 80);
    const titleWidth = ctx.measureText(title).width;
    ctx.textAlign = "right";
    legibleText(ctx, title, 192, 23, `500 11px ${FONT}`, "#d0d0d0");
    ctx.textAlign = "left";

    // Dot in the rating colour, with a dark ring so it shows on any background.
    ctx.beginPath();
    ctx.arc(17, 19, 6.5, 0, Math.PI * 2);
    ctx.fillStyle = "rgba(0,0,0,0.35)";
    ctx.fill();
    ctx.beginPath();
    ctx.arc(17, 19, 5.5, 0, Math.PI * 2);
    ctx.fillStyle = s.ratingColor;
    ctx.fill();

    // Rating in white, shrunk to fit beside the name ("Extremely poor" is long).
    const ratingMax = 192 - titleWidth - 8 - 29;
    const size = fittingSize(ctx, s.rating, "bold", 19, 13, ratingMax);
    ctx.font = `bold ${size}px ${FONT}`;
    legibleText(ctx, ellipsis(ctx, s.rating, ratingMax), 29, 26, `bold ${size}px ${FONT}`, "#ffffff");

    drawColumn(ctx, 10, "PM2.5", s.pm25, s.pm25Color, s.pm25 === "--" ? "" : s.unit);
    drawColumn(ctx, 104, "PM10", s.pm10, s.pm10Color, s.pm10 === "--" ? "" : s.unit);

    return canvas.toDataURL("image/png");
}
