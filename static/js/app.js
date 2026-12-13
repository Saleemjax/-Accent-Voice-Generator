const $ = (id) => document.getElementById(id);

let voiceLibrary = {};
let selectedVoiceId = null;
let previewAudio = new Audio();
let activePreviewBtn = null;
let activePreviewVoiceId = null;
let pollingHandle = null;
let progressHandle = null;
let previewRequestId = 0;
let isGenerating = false;
let generationStartedAt = 0;
const MAX_TEXT_LENGTH = 2000;
const previewCache = new Map();

const elements = {
    textInput: $('textInput'),
    charCounter: $('charCounter'),
    metricChars: $('metricChars'),
    metricWords: $('metricWords'),
    metricDuration: $('metricDuration'),
    speedSlider: $('speedSlider'),
    speedValue: $('speedValue'),
    pitchSlider: $('pitchSlider'),
    pitchValue: $('pitchValue'),
    volumeSlider: $('volumeSlider'),
    volumeValue: $('volumeValue'),
    naturalMode: $('naturalMode'),
    expressivenessSlider: $('expressivenessSlider'),
    expressivenessValue: $('expressivenessValue'),
    stabilitySlider: $('stabilitySlider'),
    stabilityValue: $('stabilityValue'),
    pauseSlider: $('pauseSlider'),
    pauseValue: $('pauseValue'),
    accentSelect: $('accentSelect'),
    voiceSearch: $('voiceSearch'),
    voiceList: $('voiceList'),
    selectedVoiceSummary: $('selectedVoiceSummary'),
    generateButton: $('generateButton'),
    statusText: $('statusText'),
    statusDot: $('statusDot'),
    jobProgress: $('jobProgress'),
    errorMessage: $('errorMessage'),
    audioOutput: $('audioOutput'),
    audioPlayer: $('audioPlayer'),
    downloadButton: $('downloadButton'),
    toast: $('toast'),
    actionPanel: $('actionPanel'),
    sampleTextButton: $('sampleTextButton'),
    clearTextButton: $('clearTextButton')
};

const PRESETS = {
    default: { rate: 0, pitch: 0 },
    ad: { rate: 14, pitch: 4 },
    story: { rate: -8, pitch: -2 },
    podcast: { rate: -2, pitch: 1 }
};

function showToast(message) {
    elements.toast.textContent = message;
    elements.toast.classList.add('show');
    clearTimeout(showToast._timer);
    showToast._timer = setTimeout(() => elements.toast.classList.remove('show'), 1800);
}

function showError(message) {
    elements.errorMessage.textContent = message;
    elements.errorMessage.classList.remove('hidden');
}

function hideError() {
    elements.errorMessage.classList.add('hidden');
}

function setStatus(text, done = false) {
    elements.statusText.textContent = text;
    elements.statusDot.classList.toggle('ok', done);
}

function setProgress(percent) {
    elements.jobProgress.style.width = `${Math.max(0, Math.min(100, percent))}%`;
}

function resetPreviewButton(btn) {
    if (!btn) return;
    const card = btn.closest('.voice-card');
    const bar = card ? card.querySelector('.progress-bar') : null;
    btn.classList.remove('playing', 'loading');
    btn.disabled = false;
    btn.title = 'Play voice preview';
    if (bar) {
        bar.style.width = '0%';
    }
}

function stopActivePreview() {
    if (previewAudio) {
        previewAudio.pause();
        previewAudio.currentTime = 0;
    }
    resetPreviewButton(activePreviewBtn);
    activePreviewBtn = null;
    activePreviewVoiceId = null;
}

function updateTextStats() {
    const text = elements.textInput.value || '';
    const chars = text.length;
    const words = text.trim() ? text.trim().split(/\s+/).length : 0;
    const estSeconds = Math.max(0, Math.round(words / 2.6));

    elements.charCounter.textContent = `${chars} / ${MAX_TEXT_LENGTH}`;
    elements.charCounter.classList.toggle('text-rose-300', chars > MAX_TEXT_LENGTH);
    elements.metricChars.textContent = chars;
    elements.metricWords.textContent = words;
    elements.metricDuration.textContent = `${estSeconds}s`;
    const invalid = !text.trim() || chars > MAX_TEXT_LENGTH;
    elements.generateButton.disabled = isGenerating || invalid;
    elements.generateButton.classList.toggle('opacity-60', isGenerating || invalid);
}

function updateControlLabels() {
    elements.speedValue.textContent = `${elements.speedSlider.value}%`;
    elements.pitchValue.textContent = `${elements.pitchSlider.value}Hz`;
    elements.volumeValue.textContent = `${elements.volumeSlider.value}%`;
    elements.expressivenessValue.textContent = `${elements.expressivenessSlider.value}`;
    elements.stabilityValue.textContent = `${elements.stabilitySlider.value}`;
    elements.pauseValue.textContent = `${elements.pauseSlider.value}ms`;
    elements.audioPlayer.volume = Number(elements.volumeSlider.value) / 100;

    const disabled = !elements.naturalMode.checked;
    elements.expressivenessSlider.disabled = disabled;
    elements.stabilitySlider.disabled = disabled;
    elements.pauseSlider.disabled = disabled;
    [elements.expressivenessSlider, elements.stabilitySlider, elements.pauseSlider].forEach((el) => {
        el.classList.toggle('opacity-50', disabled);
    });
}

function getFilteredVoices() {
    const accent = elements.accentSelect.value;
    let all = [];

    if (accent === '__all_english__') {
        all = Object.entries(voiceLibrary).flatMap(([accentName, data]) =>
            (data.voices || []).map((voice) => ({ ...voice, _accentName: accentName }))
        );
    } else {
        all = (voiceLibrary[accent]?.voices || []).map((voice) => ({ ...voice, _accentName: accent }));
    }

    const q = elements.voiceSearch.value.trim().toLowerCase();
    if (!q) return all;

    return all.filter((v) => {
        const hay = `${v.name} ${v.gender} ${v.style} ${v.id} ${v._accentName}`.toLowerCase();
        return hay.includes(q);
    });
}

function renderAccentOptions() {
    const options = ['<option value="__all_english__">All English</option>'];
    Object.keys(voiceLibrary).forEach((accent) => {
        options.push(`<option value="${accent}">${voiceLibrary[accent].flag} ${accent}</option>`);
    });
    elements.accentSelect.innerHTML = options.join('');
    if (!elements.accentSelect.value) {
        elements.accentSelect.value = '__all_english__';
    }
}
function renderVoiceList() {
    const voices = getFilteredVoices();
    if (!selectedVoiceId && voices.length > 0) {
        selectedVoiceId = voices[0].id;
    }
    if (selectedVoiceId && !voices.some(v => v.id === selectedVoiceId) && voices.length > 0) {
        selectedVoiceId = voices[0].id;
    }

    elements.voiceList.innerHTML = voices.length === 0
        ? '<div class="p-4 text-sm text-slate-400">No voices match your search.</div>'
        : voices.map(voice => {
            const selected = voice.id === selectedVoiceId;
            return `
                <div class="voice-card ${selected ? 'selected' : ''} rounded-lg border border-slate-600/60 bg-slate-900/60 p-3" data-voice-id="${voice.id}">
                    <div class="flex items-center gap-3">
                        <button class="play-btn relative flex h-11 w-11 items-center justify-center rounded-full border border-slate-500/60 bg-slate-900" type="button" aria-label="Preview ${voice.name}" title="Play voice preview" data-voice-id-preview="${voice.id}">
                            <svg class="play-icon h-5 w-5" fill="currentColor" viewBox="0 0 20 20"><path d="M10 18a8 8 0 100-16 8 8 0 000 16zM9.555 7.168A1 1 0 008 8v4a1 1 0 001.555.832l3-2a1 1 0 000-1.664l-3-2z"></path></svg>
                            <svg class="pause-icon h-5 w-5" fill="currentColor" viewBox="0 0 20 20"><path fill-rule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zM8 7a1 1 0 00-1 1v4a1 1 0 102 0V8a1 1 0 00-1-1zm4 0a1 1 0 00-1 1v4a1 1 0 102 0V8a1 1 0 00-1-1z" clip-rule="evenodd"></path></svg>
                        </button>
                        <div class="min-w-0 flex-1">
                            <div class="truncate font-semibold">${voice.name}</div>
                            <div class="truncate text-xs text-slate-400">${voice.gender} | ${voice.style}${elements.accentSelect.value === "__all_english__" ? ` | ${voice._accentName}` : ""}</div>
                        </div>
                    </div>
                    <div class="progress-bar"></div>
                </div>
            `;
        }).join('');

    elements.voiceList.querySelectorAll('.voice-card').forEach(card => {
        card.addEventListener('click', (e) => {
            if (!e.target.closest('.play-btn')) {
                selectedVoiceId = card.dataset.voiceId;
                renderVoiceList();
                showToast('Voice selected');
            }
        });
    });

    elements.voiceList.querySelectorAll('.play-btn').forEach(btn => {
        btn.addEventListener('click', () => handlePreview(btn));
    });

    updateSelectedVoiceSummary();
}

function updateSelectedVoiceSummary() {
    const allVoices = Object.entries(voiceLibrary).flatMap(([accentName, data]) =>
        (data.voices || []).map((voice) => ({ ...voice, _accentName: accentName, _flag: data.flag }))
    );
    const voice = allVoices.find((item) => item.id === selectedVoiceId);
    if (!voice) {
        elements.selectedVoiceSummary.innerHTML = 'Select a voice to see its details here.';
        return;
    }

    elements.selectedVoiceSummary.innerHTML = `
        <div class="flex items-start justify-between gap-3">
            <div>
                <div class="text-xs uppercase tracking-[0.08em] text-amber-300">Selected voice</div>
                <div class="mt-1 text-base font-semibold text-slate-50">${voice.name}</div>
                <div class="mt-1 text-xs text-slate-400">${voice._flag} ${voice._accentName}</div>
            </div>
            <div class="rounded-full border border-slate-500/45 bg-slate-900/70 px-2.5 py-1 text-xs text-slate-200">${voice.gender}</div>
        </div>
        <div class="mt-3 text-sm text-slate-300">${voice.style}</div>
    `;
}

async function handlePreview(btn) {
    if (btn.disabled) return;

    const voiceId = btn.dataset.voiceIdPreview;
    const requestId = ++previewRequestId;

    if (activePreviewBtn === btn && !previewAudio.paused) {
        stopActivePreview();
        return;
    }

    if (activePreviewBtn && activePreviewBtn !== btn) {
        stopActivePreview();
    } else {
        resetPreviewButton(activePreviewBtn);
    }

    elements.voiceList.querySelectorAll('.play-btn').forEach(b => {
        if (b !== btn) {
            resetPreviewButton(b);
        }
    });

    activePreviewBtn = btn;
    activePreviewVoiceId = voiceId;
    btn.classList.add('loading');
    btn.disabled = true;
    try {
        let audioSrc = previewCache.get(voiceId);
        if (!audioSrc) {
            const response = await fetch(`/api/preview_voice?voice_id=${encodeURIComponent(voiceId)}`);
            const result = await response.json();
            if (!response.ok) throw new Error(result.error || 'Preview failed.');
            audioSrc = result.audio;
            previewCache.set(voiceId, audioSrc);
        }
        if (requestId !== previewRequestId) return;

        btn.classList.remove('loading');
        btn.disabled = false;
        btn.classList.add('playing');
        btn.title = 'Pause voice preview';

        previewAudio.src = audioSrc;
        previewAudio.currentTime = 0;
        await previewAudio.play();
    } catch (err) {
        if (requestId !== previewRequestId) return;
        btn.classList.remove('loading');
        btn.disabled = false;
        btn.title = 'Play voice preview';
        showError(err.message || 'Could not play preview.');
    }
}

function applyPreset(name) {
    const preset = PRESETS[name];
    if (!preset) return;
    elements.speedSlider.value = preset.rate;
    elements.pitchSlider.value = preset.pitch;

    if (name === 'ad') {
        elements.naturalMode.checked = true;
        elements.expressivenessSlider.value = 75;
        elements.stabilitySlider.value = 55;
        elements.pauseSlider.value = 240;
    } else if (name === 'story') {
        elements.naturalMode.checked = true;
        elements.expressivenessSlider.value = 68;
        elements.stabilitySlider.value = 70;
        elements.pauseSlider.value = 430;
    } else if (name === 'podcast') {
        elements.naturalMode.checked = true;
        elements.expressivenessSlider.value = 48;
        elements.stabilitySlider.value = 82;
        elements.pauseSlider.value = 320;
    } else {
        elements.naturalMode.checked = true;
        elements.expressivenessSlider.value = 60;
        elements.stabilitySlider.value = 70;
        elements.pauseSlider.value = 320;
    }

    updateControlLabels();
    showToast(`Preset: ${name}`);
}

function startSimulatedProgress() {
    clearInterval(progressHandle);
    setProgress(6);
    progressHandle = setInterval(() => {
        const current = parseFloat(elements.jobProgress.style.width) || 0;
        if (current < 88) setProgress(current + 3);
    }, 350);
}

function stopProgress(finalValue = 100) {
    clearInterval(progressHandle);
    setProgress(finalValue);
}

async function pollJob(jobId) {
    clearInterval(pollingHandle);
    pollingHandle = setInterval(async () => {
        if (Date.now() - generationStartedAt > 30 * 60 * 1000) {
            clearInterval(pollingHandle);
            stopProgress(0);
            setStatus('Timed out');
            setLoading(false);
            showError('This render is taking too long. Please try again.');
            return;
        }
        try {
            const response = await fetch(`/api/jobs/${jobId}`);
            const data = await response.json();
            if (!response.ok) throw new Error(data.error || 'Job polling failed.');

            if (data.status === 'queued') {
                setStatus('Rendering audio...');
                return;
            }
            if (data.status === 'completed') {
                clearInterval(pollingHandle);
                stopProgress(100);
                setStatus('Completed', true);
                elements.audioOutput.classList.remove('hidden');
                if (window.innerWidth < 1024) {
                    elements.audioOutput.scrollIntoView({ behavior: 'smooth', block: 'start' });
                }
                elements.audioPlayer.src = data.audio;
                elements.downloadButton.href = data.audio;
                elements.audioPlayer.volume = Number(elements.volumeSlider.value) / 100;
                setLoading(false);
                showToast('Audio ready');
                elements.audioPlayer.play().catch(() => {
                    showToast('Audio is ready. Press play to listen.');
                });
                return;
            }
            if (data.status === 'failed') {
                throw new Error(data.error || 'Synthesis failed.');
            }
        } catch (err) {
            clearInterval(pollingHandle);
            stopProgress(0);
            setStatus('Failed');
            setLoading(false);
            showError(err.message || 'Unable to fetch job status.');
        }
    }, 650);
}

function setLoading(isLoading) {
    isGenerating = isLoading;
    if (!isLoading) {
        updateTextStats();
        return;
    }
    elements.generateButton.disabled = true;
    elements.generateButton.classList.add('opacity-60');
    hideError();
    setStatus('Queueing render...');
}

async function handleGenerate() {
    if (isGenerating) return;
    const payload = {
        text: elements.textInput.value,
        voice_id: selectedVoiceId,
        rate: Number(elements.speedSlider.value),
        pitch: Number(elements.pitchSlider.value),
        natural: {
            enabled: elements.naturalMode.checked,
            expressiveness: Number(elements.expressivenessSlider.value),
            stability: Number(elements.stabilitySlider.value),
            sentence_pause_ms: Number(elements.pauseSlider.value),
            cleanup_text: true
        }
    };

    if (!payload.text.trim()) {
        showError('Enter text before generating speech.');
        return;
    }
    if (payload.text.length > MAX_TEXT_LENGTH) {
        showError(`Keep your script under ${MAX_TEXT_LENGTH} characters.`);
        return;
    }
    if (!payload.voice_id) {
        showError('Select a voice before generating speech.');
        return;
    }

    setLoading(true);
    generationStartedAt = Date.now();
    startSimulatedProgress();
    if (window.innerWidth < 1024 && elements.actionPanel) {
        elements.actionPanel.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }

    try {
        const response = await fetch('/api/synthesize_async', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || 'Could not create synthesis job.');

        setStatus('Job accepted');
        await pollJob(result.job_id);
    } catch (err) {
        stopProgress(0);
        setLoading(false);
        setStatus('Failed');
        showError(err.message || 'Synthesis failed.');
    }
}

async function initialize() {
    try {
        const [voicesResponse, statsResponse] = await Promise.all([
            fetch('/api/voices'),
            fetch('/api/stats')
        ]);
        if (!voicesResponse.ok) throw new Error('Voice library is unavailable. Refresh the page to try again.');
        voiceLibrary = await voicesResponse.json();
        renderAccentOptions();
        renderVoiceList();
        updateTextStats();
        updateControlLabels();

        if (statsResponse.ok) {
            const stats = await statsResponse.json();
            setStatus(`Ready · ${stats.voices_available} voices`, true);
        } else {
            setStatus('Ready', true);
        }
    } catch (err) {
        showError('Failed to initialize voice library.');
    }
}

elements.accentSelect.addEventListener('change', () => {
    selectedVoiceId = null;
    renderVoiceList();
});
elements.voiceSearch.addEventListener('input', renderVoiceList);
elements.textInput.addEventListener('input', updateTextStats);
elements.speedSlider.addEventListener('input', updateControlLabels);
elements.pitchSlider.addEventListener('input', updateControlLabels);
elements.volumeSlider.addEventListener('input', updateControlLabels);
elements.naturalMode.addEventListener('change', updateControlLabels);
elements.expressivenessSlider.addEventListener('input', updateControlLabels);
elements.stabilitySlider.addEventListener('input', updateControlLabels);
elements.pauseSlider.addEventListener('input', updateControlLabels);
elements.generateButton.addEventListener('click', handleGenerate);
elements.sampleTextButton.addEventListener('click', () => {
    elements.textInput.value = 'Welcome to JAx. This short sample helps you preview a voice, adjust the pacing, and generate polished narration quickly.';
    updateTextStats();
    showToast('Sample text added');
});
elements.clearTextButton.addEventListener('click', () => {
    elements.textInput.value = '';
    updateTextStats();
    elements.textInput.focus();
    showToast('Script cleared');
});

document.querySelectorAll('.preset-btn').forEach(btn => {
    btn.addEventListener('click', () => applyPreset(btn.dataset.preset));
});

document.addEventListener('keydown', (event) => {
    if (event.ctrlKey && event.key === 'Enter') {
        event.preventDefault();
        handleGenerate();
    }
});

previewAudio.addEventListener('timeupdate', () => {
    if (!activePreviewBtn) return;
    const card = activePreviewBtn.closest('.voice-card');
    const bar = card ? card.querySelector('.progress-bar') : null;
    if (bar && previewAudio.duration) {
        bar.style.width = `${(previewAudio.currentTime / previewAudio.duration) * 100}%`;
    }
});

previewAudio.addEventListener('ended', () => {
    stopActivePreview();
});

initialize();
