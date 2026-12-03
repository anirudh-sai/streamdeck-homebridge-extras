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
