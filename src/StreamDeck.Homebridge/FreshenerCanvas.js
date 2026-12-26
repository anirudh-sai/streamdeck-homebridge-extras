// Draws the air freshener dial strip (200 x 100) and key (144 x 144) as PNG images: when it last
// sprayed, why, and what a press does. Transparent background and haloed text, like the other
// strips. The plugin builds the model (Freshener.fs); this file only draws.

const FONT = "-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif";
const GREY = "#9e9e9e";
const ACCENT = "#80cbc4";
const TONES = { good: "#66bb6a", warn: "#ffca28", bad: "#ef5350", accent: ACCENT, grey: "#bdbdbd" };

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

/** Text that reads on any wallpaper, shrunk from max to min px to fit, then cut short. */
function fitted(ctx, text, x, y, weight, max, min, maxWidth, color) {
    let size = max;
    for (; size >= min; size--) {
        ctx.font = `${weight} ${size}px ${FONT}`;
        if (ctx.measureText(text).width <= maxWidth) break;
    }
    let shown = text;
    if (ctx.measureText(text).width > maxWidth) {
        while (shown.length > 1 && ctx.measureText(shown + "…").width > maxWidth) shown = shown.slice(0, -1);
        shown += "…";
    }
    ctx.lineJoin = "round";
    ctx.save();
    ctx.shadowColor = "rgba(0,0,0,0.9)";
    ctx.shadowBlur = 6;
    ctx.lineWidth = 4;
    ctx.strokeStyle = "rgba(0,0,0,0.8)";
    ctx.strokeText(shown, x, y);
    ctx.restore();
    ctx.fillStyle = color;
    ctx.fillText(shown, x, y);
}

/** A spray can, its mist drawn while spraying (or just sprayed). x, y: top left; s: height. */
function can(ctx, x, y, s, color, mist) {
    const u = s / 24;
    ctx.save();
    ctx.shadowColor = "rgba(0,0,0,0.8)";
    ctx.shadowBlur = 4;
    ctx.fillStyle = color;
    ctx.beginPath();
    if (ctx.roundRect) ctx.roundRect(x + 8 * u, y + 9 * u, 11 * u, 15 * u, 2 * u);
    else ctx.rect(x + 8 * u, y + 9 * u, 11 * u, 15 * u);
    ctx.fill();
    ctx.fillRect(x + 10 * u, y + 5.5 * u, 7 * u, 2.5 * u);
    ctx.fillRect(x + 11 * u, y + 2 * u, 5 * u, 3 * u);
    if (mist) {
        for (const [dx, dy] of [[7, 3.5], [3.5, 1.5], [3.5, 5.5], [0.5, 0], [0.5, 3.5], [0.5, 7]]) {
            ctx.beginPath();
            ctx.arc(x + dx * u, y + dy * u, 1.1 * u, 0, Math.PI * 2);
            ctx.fill();
        }
    }
    ctx.restore();
}

/** Battery outline filled to its level, with the percent at its left. right: its right edge. */
function battery(ctx, m, right, y, px) {
    if (!(m.Battery >= 0)) return;
    const color = m.BatteryTone === "good" ? "#d0d0d0" : TONES[m.BatteryTone];
    const w = px * 1.7;
    const h = px * 0.85;
    const x = right - w - 2;
    ctx.save();
    ctx.shadowColor = "rgba(0,0,0,0.9)";
    ctx.shadowBlur = 4;
    ctx.strokeStyle = color;
    ctx.fillStyle = color;
    ctx.lineWidth = 1.5;
    ctx.strokeRect(x, y - h, w, h);
    ctx.fillRect(right - 1.5, y - h * 0.7, 2, h * 0.4);
    ctx.fillRect(x + 2, y - h + 2, Math.max(1, ((w - 4) * m.Battery) / 100), h - 4);
    ctx.restore();
    ctx.textAlign = "right";
    fitted(ctx, `${m.Battery}%`, x - 4, y, "600", px, px, 60, color);
    ctx.textAlign = "left";
}

/** Minutes → "Just now", "12 min", "2h 05m", "3 days". */
function since(min) {
    if (min < 0) return "--";
    if (min < 1) return "Just now";
    if (min < 60) return `${min} min`;
    if (min < 1440) return `${Math.floor(min / 60)}h ${String(min % 60).padStart(2, "0")}m`;
    const days = Math.floor(min / 1440);
    return `${days} day${days === 1 ? "" : "s"}`;
}

function clock(epoch) {
    if (!(epoch > 0)) return "";
    const d = new Date(epoch * 1000);
    return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

/** [big, line under it] */
function content(m) {
    if (m.Busy) return ["Spraying…", ""];
    if (m.AgoMin < 0) return ["--", "no spray yet"];
    const at = [m.AgoMin < 1440 ? `at ${clock(m.LastSpray)}` : "", m.Reason].filter(Boolean).join(" · ");
    return [m.AgoMin < 1 ? "Just now" : `${since(m.AgoMin)} ago`, at];
}

export function renderDial(m) {
    const [canvas, ctx] = newCanvas(200, 100);
    ctx.textAlign = "left";
    can(ctx, 5, 4, 20, ACCENT, m.Busy);
    fitted(ctx, `${m.Title || "Freshener"} · Last spray`, 30, 19, "500", 12, 9, m.Battery >= 0 ? 112 : 164, "#d0d0d0");
    battery(ctx, m, 195, 19, 11);
    const [big, small] = content(m);
    fitted(ctx, big, 8, 52, "bold", 28, 16, 184, m.AgoMin < 0 && !m.Busy ? GREY : "#ffffff");
    fitted(ctx, small, 8, 71, "600", 13, 10, 184, GREY);
    ctx.textAlign = "center";
    fitted(ctx, m.Note || "Press to spray", 100, 93, "600", 13, 10, 190, TONES[m.NoteTone] || TONES.grey);
    return canvas.toDataURL("image/png");
}

export function renderKey(m) {
    const [canvas, ctx] = newCanvas(144, 144);
    ctx.textAlign = "left";
    can(ctx, 8, 6, 26, ACCENT, m.Busy);
    fitted(ctx, m.Title || "Freshener", 40, 21, "600", 15, 10, 98, "#ffffff");
    battery(ctx, m, 136, 40, 12);
    ctx.textAlign = "center";
    const big = m.Busy ? "Spraying…" : since(m.AgoMin);
    fitted(ctx, big, 72, 78, "bold", 34, 16, 130, m.AgoMin < 0 && !m.Busy ? GREY : "#ffffff");
    const small = m.Busy ? "" : m.AgoMin < 0 ? "no spray yet" : m.AgoMin < 1 ? "sprayed" : "since spray";
    fitted(ctx, small, 72, 98, "600", 14, 10, 130, GREY);
    fitted(ctx, m.Note || "Press to spray", 72, 126, "600", 14, 10, 132, TONES[m.NoteTone] || TONES.grey);
    return canvas.toDataURL("image/png");
}
