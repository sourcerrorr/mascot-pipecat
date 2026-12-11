import { setStatus } from './ui.js';
import { playbackCtx, clearAudio } from './audio.js';
import { loadSprites, startRenderer } from './mascot.js';
import { startVAD, startIdleTimer, stopVAD } from './vad.js';
import { connectWS, disconnectWS } from './ws.js';

const startBtn = document.getElementById("start-btn");
const stopBtn = document.getElementById("stop-btn");

let spritesLoaded = false;

startBtn.addEventListener("click", async () => {
    startBtn.disabled = true;
    setStatus("Loading mascot...");
    try {
        if (!spritesLoaded) {
            await loadSprites();
            startRenderer();
            spritesLoaded = true;
        }
        setStatus("Loading VAD model...");
        await playbackCtx.resume();
        connectWS();
        await startVAD();
        setStatus("Listening...");
        startIdleTimer();
        startBtn.style.display = "none";
        stopBtn.style.display = "inline-block";
    } catch (err) {
        setStatus(`Error: ${err.message}`);
        console.error(err);
        startBtn.disabled = false;
    }
});

stopBtn.addEventListener("click", () => {
    stopVAD();
    clearAudio();
    disconnectWS();
    setStatus("Stopped");
    stopBtn.style.display = "none";
    startBtn.style.display = "";
    startBtn.disabled = false;
});

// ── Provider switcher (custom dropdowns) ───────────────────
const ALL_KEYS = ["language", "stt", "llm", "tts"];
const groups = document.querySelectorAll(".provider-group");
const providerData = {};  // { stt: { options: [...], current: "..." }, language: {...}, ... }

function renderGroup(key) {
    const info = providerData[key];
    if (!info) return;
    const group = document.querySelector(`.provider-group[data-key="${key}"]`);
    group.querySelector(".provider-value").textContent = info.current;
    const menu = group.querySelector(".provider-menu");
    menu.innerHTML = "";
    for (const opt of info.options) {
        const item = document.createElement("div");
        item.textContent = opt;
        item.dataset.value = opt;
        if (opt === info.current) item.classList.add("active");
        menu.appendChild(item);
    }
}

// Event delegation: one handler on the settings bar for all clicks
document.querySelector(".settings-bar").addEventListener("click", (e) => {
    e.stopPropagation();

    // Clicked a menu item?
    const menuItem = e.target.closest(".provider-menu div");
    if (menuItem) {
        const group = menuItem.closest(".provider-group");
        const key = group.dataset.key;
        const value = menuItem.dataset.value;
        group.querySelector(".provider-menu").classList.remove("open");
        if (value && value !== providerData[key]?.current) {
            updateProvider(key, value);
        }
        return;
    }

    // Clicked a button?
    const btn = e.target.closest(".provider-btn");
    if (btn) {
        const group = btn.closest(".provider-group");
        const menu = group.querySelector(".provider-menu");
        const wasOpen = menu.classList.contains("open");
        closeAllMenus();
        if (!wasOpen) menu.classList.add("open");
        return;
    }
});

function closeAllMenus() {
    for (const g of groups) g.querySelector(".provider-menu").classList.remove("open");
}

document.addEventListener("click", closeAllMenus);

function applyResponse(data) {
    for (const key of ALL_KEYS) {
        providerData[key] = { options: data[key + "_options"], current: data[key] };
        renderGroup(key);
    }
}

async function loadProviders() {
    try {
        const res = await fetch("/config/providers");
        const data = await res.json();
        applyResponse(data);
    } catch (err) {
        console.error("Failed to load providers:", err);
    }
}

async function updateProvider(key, value) {
    try {
        const res = await fetch("/config/providers", {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ [key]: value }),
        });
        if (res.ok) {
            applyResponse(await res.json());
        } else {
            console.error("Provider update failed:", await res.text());
            await loadProviders();
        }
    } catch (err) {
        console.error("Provider update failed:", err);
    }
}

loadProviders();
