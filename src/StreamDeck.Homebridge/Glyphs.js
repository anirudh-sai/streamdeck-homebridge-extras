// Drawn glyphs in the style of Apple's system symbols (speaker.wave.3.fill, sun.max.fill),
// so the strips look native instead of using emoji. Each draws at left edge x, centred on cy,
// `size` tall, in `color`, with a soft shadow for legibility, and returns its width.

function shadowed(ctx, size, draw) {
    ctx.save();
    ctx.shadowColor = "rgba(0,0,0,0.55)";
    ctx.shadowBlur = Math.max(2, size * 0.12);
    draw();
    ctx.restore();
}

/**
 * Speaker with sound waves. waves: 0-3 (by level, as the system volume shows it); muted: a
 * slash instead of waves.
 */
export function speakerGlyph(ctx, x, cy, size, color, waves = 3, muted = false) {
    const s = size;
    shadowed(ctx, s, () => {
        ctx.fillStyle = color;
        ctx.strokeStyle = color;
        ctx.lineJoin = "round";
        ctx.lineCap = "round";
        // Body and cone, corners softened by a thin stroke of the same colour.
        ctx.lineWidth = s * 0.06;
        ctx.beginPath();
        ctx.moveTo(x + s * 0.03, cy - s * 0.15);
        ctx.lineTo(x + s * 0.2, cy - s * 0.15);
        ctx.lineTo(x + s * 0.42, cy - s * 0.38);
        ctx.lineTo(x + s * 0.42, cy + s * 0.38);
        ctx.lineTo(x + s * 0.2, cy + s * 0.15);
        ctx.lineTo(x + s * 0.03, cy + s * 0.15);
        ctx.closePath();
        ctx.fill();
        ctx.stroke();
        ctx.lineWidth = s * 0.075;
        if (muted) {
            ctx.beginPath();
            ctx.moveTo(x + s * 0.55, cy - s * 0.16);
            ctx.lineTo(x + s * 0.83, cy + s * 0.16);
            ctx.moveTo(x + s * 0.83, cy - s * 0.16);
            ctx.lineTo(x + s * 0.55, cy + s * 0.16);
            ctx.stroke();
            return;
        }
        [0.2, 0.36, 0.52].forEach((r, i) => {
            ctx.globalAlpha = i < waves ? 1 : 0.28;
            ctx.beginPath();
            ctx.arc(x + s * 0.38, cy, s * r, -0.78, 0.78);
            ctx.stroke();
        });
        ctx.globalAlpha = 1;
    });
    return s * 0.95;
}

/** Sun: a disc with eight short rounded rays. */
export function sunGlyph(ctx, x, cy, size, color) {
    const s = size;
    const cx = x + s / 2;
    shadowed(ctx, s, () => {
        ctx.fillStyle = color;
        ctx.strokeStyle = color;
        ctx.lineCap = "round";
        ctx.lineWidth = s * 0.085;
        ctx.beginPath();
        ctx.arc(cx, cy, s * 0.2, 0, Math.PI * 2);
        ctx.fill();
        for (let i = 0; i < 8; i++) {
            const a = (i * Math.PI) / 4;
            ctx.beginPath();
            ctx.moveTo(cx + Math.cos(a) * s * 0.33, cy + Math.sin(a) * s * 0.33);
            ctx.lineTo(cx + Math.cos(a) * s * 0.45, cy + Math.sin(a) * s * 0.45);
            ctx.stroke();
        }
    });
    return s;
}

/** The waves a level (0-100) shows, as the system volume does. */
export function wavesFor(level) {
    if (!(level > 0)) return 0;
    return level < 34 ? 1 : level < 67 ? 2 : 3;
}

/** Dolby's double-D: two D shapes back to back, h tall, left edge x, centred on cy. */
export function dolbyGlyph(ctx, x, cy, h) {
    const r = h / 2;
    const top = cy - r;
    const stem = h * 0.12;
    // Left: flat side left, curve facing the middle. Right: mirrored.
    ctx.beginPath();
    ctx.moveTo(x, top);
    ctx.lineTo(x + stem, top);
    ctx.arc(x + stem, cy, r, -Math.PI / 2, Math.PI / 2);
    ctx.lineTo(x, top + h);
    ctx.closePath();
    ctx.fill();
    const right = x + 2 * (stem + r) + h * 0.08;
    ctx.beginPath();
    ctx.moveTo(right, top);
    ctx.lineTo(right - stem, top);
    ctx.arc(right - stem, cy, r, -Math.PI / 2, Math.PI / 2, true);
    ctx.lineTo(right, top + h);
    ctx.closePath();
    ctx.fill();
    return right - x;
}

const BRAND_FONT = `"Avenir Next", Avenir, "Century Gothic", -apple-system, "Segoe UI", Helvetica, Arial, sans-serif`;
const SYSTEM_FONT = "-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif";

/**
 * Format marks as the brands draw them, white: "dv" the Dolby Vision lockup (double-D,
 * "Dolby" a weight heavier than "Vision", no box); "hdr" an HDR10 badge (white outline, bold
 * text). size: the text size. Returns the width, or 0 (nothing drawn) for other kinds.
 * measure: only measure.
 */
export function brandMark(ctx, kind, x, cy, size, measure = false) {
    if (kind === "dv") {
        const glyphH = size * 0.82;
        const glyphW = glyphH * 1.2 + glyphH * 0.32;
        const heavy = `500 ${size + 1}px ${BRAND_FONT}`;
        const light = `400 ${size + 1}px ${BRAND_FONT}`;
        ctx.font = heavy;
        const dolbyW = ctx.measureText("Dolby ").width;
        ctx.font = light;
        const w = glyphW + size * 0.3 + dolbyW + ctx.measureText("Vision").width;
        if (measure) return w;
        ctx.save();
        ctx.shadowColor = "rgba(0,0,0,0.6)";
        ctx.shadowBlur = 3;
        ctx.fillStyle = "#ffffff";
        dolbyGlyph(ctx, x, cy, glyphH);
        ctx.textBaseline = "middle";
        ctx.textAlign = "left";
        const tx = x + glyphW + size * 0.3;
        ctx.font = heavy;
        ctx.fillText("Dolby ", tx, cy + 0.5);
        ctx.font = light;
        ctx.fillText("Vision", tx + dolbyW, cy + 0.5);
        ctx.restore();
        return w;
    }
    if (kind === "hdr") {
        const font = `800 ${size}px ${SYSTEM_FONT}`;
        ctx.font = font;
        const h = size + 6;
        const w = ctx.measureText("HDR10").width + size * 0.8;
        if (measure) return w;
        ctx.save();
        ctx.shadowColor = "rgba(0,0,0,0.6)";
        ctx.shadowBlur = 3;
        ctx.strokeStyle = "#ffffff";
        ctx.lineWidth = Math.max(1.2, size * 0.11);
        const y = cy - h / 2;
        ctx.beginPath();
        if (ctx.roundRect) ctx.roundRect(x + 0.75, y + 0.75, w - 1.5, h - 1.5, size * 0.28);
        else ctx.rect(x + 0.75, y + 0.75, w - 1.5, h - 1.5);
        ctx.stroke();
        ctx.fillStyle = "#ffffff";
        ctx.font = font;
        ctx.textBaseline = "middle";
        ctx.textAlign = "center";
        ctx.fillText("HDR10", x + w / 2, cy + 0.5);
        ctx.restore();
        return w;
    }
    return 0;
}
