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
// The Dolby Vision lockup from Dolby's own artwork, white on transparent.
const DV_MARK_RATIO = 6.763;
const DV_MARK = typeof Image !== "undefined" ? new Image() : null;
/** The Dolby Vision lockup artwork (Now Playing's format badge uses it too). */
export const DV_ARTWORK = DV_MARK;
if (DV_MARK) DV_MARK.src = "data:image/png;base64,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";

export function brandMark(ctx, kind, x, cy, size, measure = false) {
    if (kind === "dv" && DV_MARK && DV_MARK.complete && DV_MARK.naturalWidth) {
        // Cap height to descender, as the artwork is cropped: a little taller than the text size.
        const h = size * 1.2;
        const w = h * DV_MARK_RATIO;
        if (measure) return w;
        ctx.save();
        ctx.shadowColor = "rgba(0,0,0,0.6)";
        ctx.shadowBlur = 3;
        ctx.drawImage(DV_MARK, x, cy - h * 0.42, w, h);
        ctx.restore();
        return w;
    }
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
