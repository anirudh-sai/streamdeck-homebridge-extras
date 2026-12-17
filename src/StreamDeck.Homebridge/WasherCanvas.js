// Draws the washer dial strip (200 x 100) and key (144 x 144) as PNG images, and reads the
// washer's status from homebridge-samsung-washer-local's read-only JSON. Transparent
// background and haloed text, like the other strips. The plugin builds the model (Washer.fs);
// this file only fetches and draws.

const FONT = "-apple-system, 'Segoe UI', Helvetica, Arial, sans-serif";
const GREY = "#9e9e9e";
const TONES = {
    running: "#80deea",
    ending: "#ffca28",
    paused: "#ffca28",
    drain: "#b39ddb",
    done: "#4caf50",
    idle: GREY,
    off: "#757575",
};
const HINT_TONES = { accent: "#4caf50", warn: "#ffca28", grey: "#bdbdbd" };

/**
 * Reads the washer's status JSON. Resolves to the status, or { error }; never rejects.
 */
export async function fetchWasher(url) {
    if (!url) return { error: "Set the Homebridge host" };
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 5000);
    try {
        const response = await fetch(url, { signal: controller.signal, cache: "no-store" });
        if (response.status === 404) return { error: "Washer plugin too old" };
        if (!response.ok) return { error: `Washer error ${response.status}` };
        return await response.json();
    } catch (e) {
        return { error: "Washer plugin offline" };
    } finally {
        clearTimeout(timer);
    }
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

/** Text that reads on any wallpaper (keys and strips are transparent). */
function haloText(ctx, text, x, y, font, color) {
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

function ellipsis(ctx, text, maxWidth) {
    if (ctx.measureText(text).width <= maxWidth) return text;
    let t = text;
    while (t.length > 1 && ctx.measureText(t + "…").width > maxWidth) t = t.slice(0, -1);
    return t + "…";
}

/** Shrinks text from max to min px to fit maxWidth, then cuts it short. Returns its width. */
function fitted(ctx, text, x, y, weight, max, min, maxWidth, color) {
    let size = max;
    for (; size > min; size--) {
        ctx.font = `${weight} ${size}px ${FONT}`;
        if (ctx.measureText(text).width <= maxWidth) break;
    }
    const font = `${weight} ${size}px ${FONT}`;
    ctx.font = font;
    const shown = ellipsis(ctx, text, maxWidth);
    haloText(ctx, shown, x, y, font, color);
    ctx.font = font;
    return ctx.measureText(shown).width;
}

function dot(ctx, x, y, r, color) {
    ctx.beginPath();
    ctx.arc(x, y, r + 1, 0, Math.PI * 2);
    ctx.fillStyle = "rgba(0,0,0,0.35)";
    ctx.fill();
    ctx.beginPath();
    ctx.arc(x, y, r, 0, Math.PI * 2);
    ctx.fillStyle = color;
    ctx.fill();
}

function roundedPath(ctx, x, y, w, h, r) {
    ctx.beginPath();
    if (ctx.roundRect) ctx.roundRect(x, y, w, h, r);
    else ctx.rect(x, y, w, h);
}

/** A thin progress bar: a dark track, filled to pct. */
function bar(ctx, x, y, w, h, pct, color) {
    ctx.save();
    ctx.shadowColor = "rgba(0,0,0,0.8)";
    ctx.shadowBlur = 4;
    roundedPath(ctx, x, y, w, h, h / 2);
    ctx.fillStyle = "rgba(255,255,255,0.18)";
    ctx.fill();
    ctx.restore();
    if (pct > 0) {
        roundedPath(ctx, x, y, Math.max(h, (w * Math.min(100, pct)) / 100), h, h / 2);
        ctx.fillStyle = color;
        ctx.fill();
    }
}

/** Ring around a key that wants attention (done, the last minutes). */
function ring(ctx, color) {
    ctx.save();
    ctx.shadowColor = "rgba(0,0,0,0.8)";
    ctx.shadowBlur = 4;
    ctx.lineWidth = 3;
    roundedPath(ctx, 4, 4, 136, 136, 22);
    ctx.strokeStyle = color;
    ctx.stroke();
    ctx.restore();
}

/** 92 → "1h 32m", 8 → "8 min". */
function duration(min) {
    if (min == null || min < 0) return "--";
    if (min >= 60) return `${Math.floor(min / 60)}h ${String(min % 60).padStart(2, "0")}m`;
    return `${min} min`;
}

/** The large line and its colour. */
function mainText(m) {
    switch (m.Phase) {
        case "done":
            return ["Done", TONES.done];
        case "idle":
            return ["Ready", GREY];
        case "off":
            return ["Off", TONES.off];
        case "paused":
            return ["Paused", TONES.paused];
        default:
            return [duration(m.RemainingMin), m.Phase === "ending" ? TONES.ending : "#ffffff"];
    }
}

/** The stage line: "Wash", "Drain/Spin", or the course when there is no stage. */
function stageText(m) {
    if (m.Phase === "drain") return m.Stage ? `Drain/Spin · ${m.Stage}` : "Drain/Spin";
    if (m.Phase === "done") return m.Course || "Cycle finished";
    if (m.Phase === "idle" || m.Phase === "off") return m.Course || "";
    return m.Stage || m.Course || "";
}

const showsProgress = (m) => ["running", "ending", "paused", "drain"].includes(m.Phase);

/** The stages as dots: done ones filled, the current one larger. */
function stageDots(ctx, m, x, y, w, color) {
    const stages = (m.Stages || []).filter((s) => s !== "Finish");
    if (stages.length < 2) return false;
    const current = stages.indexOf(m.Stage);
    const step = w / (stages.length - 1);
    ctx.save();
    ctx.shadowColor = "rgba(0,0,0,0.8)";
    ctx.shadowBlur = 3;
    ctx.strokeStyle = "rgba(255,255,255,0.25)";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(x, y);
    ctx.lineTo(x + w, y);
    ctx.stroke();
    ctx.restore();
    stages.forEach((s, i) => {
        const past = current >= 0 && i < current;
        const now = i === current;
        dot(ctx, x + i * step, y, now ? 5 : 3.5, now || past ? color : "#616161");
    });
    return true;
}

// Dial strip ----------------------------------------------------------------

export function renderDial(m) {
    const [canvas, ctx] = newCanvas(200, 100);
    const tone = TONES[m.Phase] || GREY;

    dot(ctx, 12, 15, 4, m.Error ? GREY : tone);
    ctx.textAlign = "left";
    const title = m.Course && !m.Error ? `${m.Title} · ${m.Course}` : m.Title || "Washer";
    fitted(ctx, title, 22, 19, "500", 12, 10, 172, "#d0d0d0");

    if (m.Error) {
        fitted(ctx, m.Error, 8, 60, "bold", 20, 13, 184, GREY);
        return canvas.toDataURL("image/png");
    }

    const [big, bigColor] = mainText(m);
    const w = fitted(ctx, big, 8, 54, "bold", 30, 18, 110, bigColor);
    if (showsProgress(m) && m.Phase !== "paused") haloText(ctx, "left", 8 + w + 6, 54, `600 12px ${FONT}`, GREY);

    // The stage on the right.
    ctx.textAlign = "right";
    const stage = m.Phase === "drain" ? m.Stage || "Drain/Spin" : stageText(m);
    fitted(ctx, stage, 194, 52, "600", 14, 10, 190 - w - (showsProgress(m) ? 40 : 14), tone);
    ctx.textAlign = "left";

    if (showsProgress(m)) {
        if (!stageDots(ctx, m, 14, 70, 172, tone)) bar(ctx, 8, 66, 184, 6, m.Pct, tone);
    } else {
        // No cycle: drum clean, then this month's energy and the week's washes (where room).
        const lines = [];
        if (m.Care) lines.push([m.Care, m.CareWarn ? TONES.ending : "#e0e0e0"]);
        for (const l of m.Stats || []) lines.push([l, GREY]);
        const rows = m.Hint ? [76] : [74, 93];
        ctx.textAlign = "left";
        rows.forEach((y, i) => {
            if (lines[i]) fitted(ctx, lines[i][0], 8, y, "600", 13, 10, 184, lines[i][1]);
        });
    }

    if (m.Hint) {
        ctx.textAlign = "center";
        fitted(ctx, m.Hint, 100, 94, "600", 13, 10, 190, HINT_TONES[m.HintTone] || "#e0e0e0");
        ctx.textAlign = "left";
    } else if (showsProgress(m) && m.Pct >= 0) {
        ctx.textAlign = "center";
        fitted(ctx, `${m.Pct}%`, 100, 94, "600", 12, 10, 190, GREY);
        ctx.textAlign = "left";
    }
    return canvas.toDataURL("image/png");
}

// Key -------------------------------------------------------------------------

export function renderKey(m) {
    const [canvas, ctx] = newCanvas(144, 144);
    const tone = TONES[m.Phase] || GREY;

    if (m.Phase === "done" || m.Phase === "ending") ring(ctx, tone);

    dot(ctx, 16, 20, 5, m.Error ? GREY : tone);
    ctx.textAlign = "left";
    fitted(ctx, m.Title || "Washer", 28, 25, "600", 15, 10, 104, "#ffffff");
    ctx.textAlign = "center";

    if (m.Error) {
        fitted(ctx, m.Error, 72, 82, "bold", 18, 11, 128, "#e0e0e0");
        return canvas.toDataURL("image/png");
    }

    const [big, bigColor] = mainText(m);
    fitted(ctx, big, 72, 78, "bold", 36, 18, 130, bigColor);

    if (showsProgress(m)) {
        bar(ctx, 16, 92, 112, 6, m.Pct, tone);
        fitted(ctx, stageText(m), 72, 126, "600", 15, 10, 130, tone);
    } else {
        // The hint (done: Drum/Spin), else a drum clean that is close, else the course.
        const [line, color] = m.Hint
            ? [m.Hint, HINT_TONES[m.HintTone] || "#e0e0e0"]
            : m.Care && m.CareWarn
              ? [m.Care, TONES.ending]
              : [stageText(m) || m.Care, "#e0e0e0"];
        fitted(ctx, line, 72, 118, "600", 14, 10, 130, color);
    }
    return canvas.toDataURL("image/png");
}
