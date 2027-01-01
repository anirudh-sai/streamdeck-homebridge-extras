// Draws the Claude Code status dial strip (200 x 100) and key (144 x 144) as PNG images:
// what Claude Code is doing on the Mac (working, waiting for you, idle) and how much of the
// plan's 5-hour and weekly limits is used. Transparent background and haloed text, like the
// other strips. The plugin builds the model (Claude.fs); this file only draws.

const FONT = "-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif";
const GREY = "#9e9e9e";
const CLAUDE = "#d97757";
const TONES = { working: CLAUDE, waiting: "#ffca28", idle: "#66bb6a", none: "#9e9e9e", offline: "#ef5350" };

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

/** Claude's spark: rounded rays of uneven length around a centre. x, y: its centre; r: radius. */
function spark(ctx, x, y, r, color) {
    const lengths = [1, 0.72, 0.95, 0.7, 1, 0.74, 0.92, 0.7, 1, 0.72, 0.95, 0.7];
    ctx.save();
    ctx.shadowColor = "rgba(0,0,0,0.8)";
    ctx.shadowBlur = 4;
    ctx.strokeStyle = color;
    ctx.lineCap = "round";
    ctx.lineWidth = Math.max(2, r * 0.26);
    lengths.forEach((len, i) => {
        const angle = (i / lengths.length) * Math.PI * 2 - Math.PI / 2;
        ctx.beginPath();
        ctx.moveTo(x + Math.cos(angle) * r * 0.22, y + Math.sin(angle) * r * 0.22);
        ctx.lineTo(x + Math.cos(angle) * r * len, y + Math.sin(angle) * r * len);
        ctx.stroke();
    });
    ctx.restore();
}

/** A bar filled to pct (0-100), its colour turning amber then red near the limit. */
function bar(ctx, x, y, w, h, pct) {
    const color = pct >= 90 ? "#ef5350" : pct >= 70 ? "#ffca28" : CLAUDE;
    ctx.save();
    ctx.shadowColor = "rgba(0,0,0,0.8)";
    ctx.shadowBlur = 4;
    ctx.fillStyle = "rgba(255,255,255,0.22)";
    ctx.fillRect(x, y, w, h);
    ctx.restore();
    if (pct > 0) {
        ctx.fillStyle = color;
        ctx.fillRect(x, y, Math.max(2, (w * Math.min(pct, 100)) / 100), h);
    }
    return color;
}

/** Minutes → "now", "12 min", "2h 05m", "3 days". */
function span(min) {
    if (min < 0) return "--";
    if (min < 1) return "now";
    if (min < 60) return `${min} min`;
    if (min < 1440) return `${Math.floor(min / 60)}h ${String(min % 60).padStart(2, "0")}m`;
    const days = Math.floor(min / 1440);
    return `${days} day${days === 1 ? "" : "s"}`;
}

function sessionsText(m) {
    const n = m.Working + m.Waiting + m.Idle;
    return `${n} session${n === 1 ? "" : "s"}`;
}

/** The worst state first: waiting for you, then working, then idle. */
function kind(m) {
    if (m.Offline) return "offline";
    if (m.Waiting > 0) return "waiting";
    if (m.Working > 0) return "working";
    if (m.Idle > 0) return "idle";
    return "none";
}

/** [big, small, line under it] for the sessions page. */
function sessionLines(m) {
    const k = kind(m);
    if (k === "offline") return ["Offline", m.Error || "", ""];
    if (k === "none") return ["No session", "Claude Code is not open", ""];
    const big = { waiting: "Needs you", working: "Working", idle: "Idle" }[k];
    const others = [];
    if (m.Waiting > 0 && k !== "waiting") others.push(`${m.Waiting} waiting`);
    if (m.Working > 0 && k !== "working") others.push(`${m.Working} working`);
    const n = m.Working + m.Waiting + m.Idle;
    const small = n > 1 ? [m.Focus, others.join(", ") || sessionsText(m)].filter(Boolean).join(" · ") : m.Focus;
    const since = m.FocusMin >= 1 ? `for ${span(m.FocusMin)}` : "";
    return [big, small, since];
}

function usageRows(m) {
    return [
        ["5h", m.FivePct, m.FiveResetMin],
        ["7d", m.WeekPct, m.WeekResetMin],
    ];
}

export function renderDial(m) {
    const [canvas, ctx] = newCanvas(200, 100);
    ctx.textAlign = "left";
    const k = kind(m);
    spark(ctx, 15, 14, 10, m.Page === 1 ? CLAUDE : TONES[k]);
    fitted(ctx, `${m.Title || "Claude"} · ${m.Page === 1 ? "Usage" : "Code"}`, 30, 19, "500", 12, 9, 164, "#d0d0d0");
    if (m.Page === 1) {
        if (m.FivePct < 0 && m.WeekPct < 0) {
            fitted(ctx, "No usage yet", 8, 56, "bold", 24, 14, 184, GREY);
            fitted(ctx, "Shown once Claude Code has answered", 8, 78, "600", 12, 9, 184, GREY);
        } else {
            usageRows(m).forEach(([label, pct, reset], i) => {
                const y = 32 + i * 30;
                fitted(ctx, label, 8, y + 14, "bold", 16, 12, 24, "#d0d0d0");
                const color = pct >= 0 ? bar(ctx, 34, y + 3, 100, 12, pct) : GREY;
                fitted(ctx, pct >= 0 ? `${pct}%` : "--", 142, y + 14, "bold", 16, 11, 52, pct >= 0 ? "#ffffff" : GREY);
                if (reset >= 0) fitted(ctx, `resets in ${span(reset)}`, 34, y + 27, "600", 11, 9, 160, color === CLAUDE ? GREY : color);
            });
        }
    } else {
        const [big, small, under] = sessionLines(m);
        fitted(ctx, big, 8, 52, "bold", 30, 16, 184, k === "none" ? GREY : TONES[k]);
        fitted(ctx, small, 8, 71, "600", 13, 10, 184, "#d0d0d0");
        fitted(ctx, under, 8, 90, "600", 13, 10, 184, GREY);
    }
    return canvas.toDataURL("image/png");
}

export function renderKey(m) {
    const [canvas, ctx] = newCanvas(144, 144);
    ctx.textAlign = "left";
    const k = kind(m);
    spark(ctx, 20, 20, 13, m.Page === 1 ? CLAUDE : TONES[k]);
    fitted(ctx, m.Title || "Claude", 42, 27, "600", 16, 10, 96, "#ffffff");
    if (m.Page === 1) {
        if (m.FivePct < 0 && m.WeekPct < 0) {
            ctx.textAlign = "center";
            fitted(ctx, "No usage", 72, 82, "bold", 26, 14, 130, GREY);
            fitted(ctx, "not seen yet", 72, 104, "600", 14, 10, 130, GREY);
        } else {
            usageRows(m).forEach(([label, pct, reset], i) => {
                const y = 44 + i * 48;
                ctx.textAlign = "left";
                fitted(ctx, label, 8, y + 16, "bold", 18, 12, 28, "#d0d0d0");
                ctx.textAlign = "right";
                fitted(ctx, pct >= 0 ? `${pct}%` : "--", 136, y + 16, "bold", 22, 12, 80, pct >= 0 ? "#ffffff" : GREY);
                ctx.textAlign = "left";
                const color = pct >= 0 ? bar(ctx, 8, y + 24, 128, 8, pct) : GREY;
                if (reset >= 0) fitted(ctx, `resets ${span(reset)}`, 8, y + 46, "600", 12, 9, 128, color === CLAUDE ? GREY : color);
            });
        }
    } else {
        ctx.textAlign = "center";
        const [big, small, under] = sessionLines(m);
        fitted(ctx, big, 72, 78, "bold", 30, 15, 132, k === "none" ? GREY : TONES[k]);
        fitted(ctx, small, 72, 100, "600", 14, 10, 132, "#d0d0d0");
        fitted(ctx, under, 72, 124, "600", 14, 10, 132, GREY);
    }
    return canvas.toDataURL("image/png");
}
