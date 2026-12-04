<script>
  import { onDestroy } from 'svelte';
  import { save as saveDialog } from '@tauri-apps/plugin-dialog';
  import { getKaraokeVideoStatus, getKaraokeVideoUrl, inTauriApp, previewKaraokeVideo, saveKaraokeVideo,
           startKaraokeVideo } from '../services/api.js';
  import { currentStep } from '../stores/appStore.js';

  export let session;
  export let backgroundUrl = null;
  export let backgroundUploading = false;

  let highlight = 'syllables';
  let mix = 'original';
  let vocalPercent = 30;
  let backingPercent = 100;
  let look = null;
  let layout = null;
  let palette = 'automatic';
  let includeBackground = true;
  let status = {};
  let error = '';
  let saving = false;
  let saved = false;
  let active = true;
  let timer;
  let requestId = 0;
  let revision = 0;
  let initialized = false;
  let previewRequest;
  let sample = null;

  $: useBackground = Boolean(backgroundUrl && includeBackground);
  $: busy = status.status === 'rendering';
  $: working = busy || saving || !!previewRequest;
  $: mixAvailable = status.audio_mixes?.includes(mix) ?? false;
  $: hasVocalLevel = mix === 'reduced' || mix === 'manual';
  $: automaticPalette = useBackground ? status.recommended_palette || 'standard' : 'standard';
  $: selectedPreset = status.color_presets?.[palette === 'automatic' ? automaticPalette : palette];
  $: if (selectedPreset) applyColors(selectedPreset.colors);
  $: options = { highlight, mix, vocal_percent: hasVocalLevel ? vocalPercent : 30,
    backing_percent: mix === 'manual' ? backingPercent : 100, use_background: useBackground, palette, look, layout };
  $: selectionKey = JSON.stringify([options, useBackground ? backgroundUrl : null]);
  $: matching = status.highlight === highlight && status.use_background === useBackground
    && status.mix === mix && status.vocal_percent === options.vocal_percent
    && status.backing_percent === options.backing_percent
    && !!look && Object.keys(look).every(key => status.look?.[key] === look[key])
    && !!layout && Object.keys(layout).every(key => status.layout?.[key] === layout[key]);
  $: colorFields = [
    { key: 'lyrics', label: 'Lyrics' }, { key: 'upcoming', label: 'Next line' },
    { key: 'highlight', label: 'Highlight' },
    ...(highlight === 'pitch' ? [{ key: 'pitch_low', label: 'Low notes' }, { key: 'pitch_high', label: 'High notes' }] : []),
    ...(!useBackground ? [{ key: 'background', label: 'Background' }] : []),
  ];
  $: ready = status.status === 'ready' && matching;
  $: if (backgroundUrl !== undefined && !backgroundUploading) refresh();
  $: if (sample && sample.key !== selectionKey) clearSample();

  onDestroy(() => {
    active = false;
    clearTimeout(timer);
    previewRequest?.abort();
    clearSample();
  });

  function clearSample() {
    if (sample) URL.revokeObjectURL(sample.url);
    sample = null;
  }

  function applyColors(colors) {
    look = { ...(look || status.default_look), ...colors };
  }

  function editColor(key, value) {
    palette = 'custom';
    applyColors({ [key]: value });
  }

  function resetLook() {
    palette = 'automatic';
    look = { ...status.default_look, ...status.color_presets?.[automaticPalette]?.colors };
  }

  async function refresh() {
    const request = ++requestId;
    clearTimeout(timer);
    try {
      const current = await getKaraokeVideoStatus(session);
      if (!active || request !== requestId) return;
      if (busy && current.status === 'ready') revision++;
      status = current;
      error = current.error || '';
      if (!initialized && current.status !== 'rendering') {
        initialized = true;
        if (current.highlight) {
          highlight = current.highlight;
          includeBackground = current.use_background || !backgroundUrl;
        }
        if (current.audio_mixes?.includes(current.mix)) mix = current.mix;
        else if (current.audio_mixes?.length && !current.audio_mixes.includes(mix)) mix = current.audio_mixes[0];
        vocalPercent = current.vocal_percent ?? 30;
        backingPercent = current.backing_percent ?? 100;
        look = { ...current.default_look, ...current.look };
        layout = { ...current.default_layout, ...current.layout };
        palette = current.palette ?? (current.look ? 'custom' : 'automatic');
      }
      if (current.status === 'rendering') timer = setTimeout(refresh, 1500);
    } catch (err) {
      if (!active || request !== requestId) return;
      error = err.message;
      if (busy) timer = setTimeout(refresh, 3000);
    }
  }

  async function render() {
    const previous = status;
    requestId++;
    status = { ...status, status: 'rendering' };
    error = '';
    saved = false;
    clearSample();
    try {
      await startKaraokeVideo(session, options);
      if (active) await refresh();
    } catch (err) {
      if (!active) return;
      status = previous;
      error = err.message.replace(/^API error \d+: /, '');
    }
  }

  async function preview() {
    const key = selectionKey;
    clearSample();
    error = '';
    previewRequest = new AbortController();
    try {
      const clip = await previewKaraokeVideo(session, options, previewRequest.signal);
      if (active && key === selectionKey) sample = { url: URL.createObjectURL(clip), key };
    } catch (err) {
      if (active) error = err.message.replace(/^API error \d+: /, '');
    } finally {
      previewRequest = null;
    }
  }

  async function save() {
    saving = true;
    saved = false;
    error = '';
    try {
      const path = await saveDialog({ defaultPath: status.filename, filters: [{ name: 'MP4 video', extensions: ['mp4'] }] });
      if (!path || !active) return;
      await saveKaraokeVideo(session, path);
      saved = true;
    } catch (err) {
      error = err.message;
    } finally {
      saving = false;
    }
  }
</script>

<div class="video-toolbar">
  <div class="settings">
    <label class="field">
      Lyric effect
      <select bind:value={highlight} disabled={working}>
        <option value="syllables">Progressive fill by syllable</option>
        <option value="words">Highlight whole words</option>
        <option value="dot">Bouncing dot + syllable fill</option>
        <option value="pitch">Pitch glow + bouncing ball</option>
      </select>
    </label>
    <label class="field">
      Color preset
      <select bind:value={palette} disabled={working || !status.color_presets}>
        <option value="automatic">Automatic · {status.color_presets?.[automaticPalette]?.label || 'Standard'}</option>
        {#each Object.entries(status.color_presets || {}) as [key, preset] (key)}
          <option value={key}>{preset.label}</option>
        {/each}
        <option value="custom">Custom</option>
      </select>
    </label>
    <label class="field">
      Audio mix
      <select bind:value={mix} disabled={working}>
        <option value="original" disabled={!status.audio_mixes?.includes('original')}>Original mix</option>
        <option value="instrumental" disabled={!status.audio_mixes?.includes('instrumental')}>Instrumental</option>
        <option value="reduced" disabled={!status.audio_mixes?.includes('reduced')}>Quieter vocals</option>
        <option value="manual" disabled={!status.audio_mixes?.includes('manual')}>Manual mix</option>
      </select>
    </label>
    {#if mix === 'manual'}
      <label class="field level">
        <span>Instrumental level <output>{backingPercent}%</output></span>
        <input type="range" min="0" max="100" step="1" bind:value={backingPercent} disabled={working} />
      </label>
    {/if}
    {#if hasVocalLevel}
      <label class="field level">
        <span>Vocal level <output>{vocalPercent}%</output></span>
        <input type="range" min="0" max="100" step="1" bind:value={vocalPercent} disabled={working} />
      </label>
    {/if}
    {#if backgroundUrl}
      <label class="checkbox"><input type="checkbox" bind:checked={includeBackground} disabled={working} /> Use song background</label>
    {/if}
  </div>

  <div class="video-actions">
    {#if status.audio_mixes && !mixAvailable}
      <button class="btn btn-secondary" on:click={() => currentStep.set(1)}>Go to Upload</button>
    {:else}
      <button class="btn btn-secondary" on:click={preview} disabled={working || backgroundUploading || !mixAvailable || !look || !layout}>
        {previewRequest ? 'Preparing preview…' : 'Preview clip'}
      </button>
      <button class="btn btn-primary" on:click={render} disabled={working || backgroundUploading || !mixAvailable || !look || !layout}>
        {busy ? 'Rendering…' : 'Render MP4'}
      </button>
    {/if}
    {#if ready}
      {#if inTauriApp}
        <button class="btn btn-secondary" on:click={save} disabled={saving}>{saving ? 'Saving…' : 'Save MP4'}</button>
      {:else}
        <a class="btn btn-secondary" href={getKaraokeVideoUrl(session, true)} download={status.filename}>Download MP4</a>
      {/if}
    {/if}
  </div>
</div>

{#if layout}
  <details class="look-options">
    <summary>Video layout</summary>
    <div class="look-fields">
      <label class="field">
        Lyric position
        <select bind:value={layout.position} disabled={working}>
          <option value="upper">Upper</option>
          <option value="center">Center</option>
          <option value="lower">Lower</option>
        </select>
      </label>
      <label class="field level">
        <span>Text size <output>{layout.text_size}%</output></span>
        <input type="range" min="70" max="125" step="1" bind:value={layout.text_size} disabled={working} />
      </label>
      <label class="field">
        Next line
        <select bind:value={layout.next_line} disabled={working}>
          <option value="near">Shortly before it starts</option>
          <option value="always">With the current line</option>
          <option value="off">Hide</option>
        </select>
      </label>
      {#if layout.next_line !== 'off'}
        <label class="field level">
          <span>Next line spacing <output>{layout.line_gap} px</output></span>
          <input type="range" min="8" max="72" step="1" bind:value={layout.line_gap} disabled={working} />
        </label>
      {/if}
      <label class="checkbox">
        <input type="checkbox" bind:checked={layout.wrap_lyrics} disabled={working} /> Wrap long lyrics
      </label>
      {#if layout.wrap_lyrics}
        <label class="checkbox">
          <input type="checkbox" bind:checked={layout.keep_phrase_visible} disabled={working} /> Keep full phrase visible
        </label>
      {/if}
      {#if highlight === 'dot' || highlight === 'pitch'}
        <label class="field">
          {highlight === 'pitch' ? 'Ball follows' : 'Dot follows'}
          <select bind:value={layout.marker_target} disabled={working}>
            <option value="automatic">Automatic · {highlight === 'pitch' ? 'Syllables' : 'Words'}</option>
            <option value="words">Words</option>
            <option value="syllables">Syllables</option>
            <option value="notes">Individual notes</option>
          </select>
        </label>
        <label class="field">
          Marker at line change
          <select bind:value={layout.marker_transition} disabled={working}>
            <option value="fade">Fade across lines</option>
            <option value="cut">Switch instantly</option>
            <option value="arc">Jump across lines</option>
          </select>
        </label>
      {/if}
      <button class="btn btn-secondary" on:click={() => layout = { ...status.default_layout }} disabled={working}>Reset layout</button>
    </div>
  </details>
{/if}

{#if look}
  <details class="look-options">
    <summary>Colors and effect strength</summary>
    <div class="look-fields">
      {#each colorFields as field (field.key)}
        <label class="field swatch">
          {field.label}
          <input type="color" value={look[field.key]} on:input={event => editColor(field.key, event.currentTarget.value)}
                 disabled={working} />
        </label>
      {/each}
      <label class="field level">
        <span>Effect strength <output>{look.strength}%</output></span>
        <input type="range" min="0" max="100" step="1" bind:value={look.strength} disabled={working} />
      </label>
      <button class="btn btn-secondary" on:click={resetLook} disabled={working}>Reset colors &amp; strength</button>
    </div>
  </details>
{/if}

{#if status.audio_mixes && !mixAvailable}
  <p>Add the original track or extract both stems in Upload.</p>
{/if}
{#if busy || previewRequest}
  <progress aria-label={busy ? 'Rendering karaoke video' : 'Preparing preview clip'}></progress>
{:else if sample}
  <p>Preview clip · up to 12 seconds</p>
  <!-- Lyrics are rendered directly into the preview. -->
  <!-- svelte-ignore a11y-media-has-caption -->
  <video controls preload="metadata" src={sample.url} aria-label="Karaoke preview clip"></video>
{:else if ready}
  <!-- The karaoke lyrics are rendered in the video itself. -->
  <!-- svelte-ignore a11y-media-has-caption -->
  <video controls preload="metadata" src={`${getKaraokeVideoUrl(session)}?render=${revision}`} aria-label="Karaoke video preview"></video>
{:else if status.status === 'outdated' || (status.status === 'ready' && !matching)}
  <p>Render again to include the latest edits or settings.</p>
{/if}
{#if error}<p class="error" role="alert">{error}</p>{/if}
{#if saved && ready}<p role="status">MP4 saved.</p>{/if}

<style>
  .video-toolbar {
    display: flex;
    flex-wrap: wrap;
    align-items: flex-end;
    justify-content: space-between;
    gap: 0.75rem 1rem;
    border-top: 1px solid #333;
    padding-top: 0.85rem;
  }
  .settings, .video-actions { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 0.65rem; }
  .settings { min-width: 0; }
  .field { display: grid; gap: 0.35rem; min-width: 0; color: #aaa; font-size: 0.8rem; }
  .level { min-width: 8rem; }
  .level span { display: flex; justify-content: space-between; gap: 0.5rem; }
  .level output { font-variant-numeric: tabular-nums; color: #ddd; }
  .level input { min-height: 2rem; margin: 0; accent-color: #4fc3f7; }
  .look-options { margin-top: 0.9rem; padding-top: 0.75rem; border-top: 1px solid #333; }
  .look-options summary { color: #ccc; cursor: pointer; font-size: 0.85rem; }
  .look-fields { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 0.75rem 1rem; padding-top: 0.75rem; }
  .swatch input {
    width: 3rem;
    height: 2.15rem;
    padding: 0.2rem;
    border: 1px solid #444;
    border-radius: 6px;
    background: #12121f;
  }
  select {
    max-width: 100%;
    padding: 0.5rem 0.65rem;
    border: 1px solid #444;
    border-radius: 6px;
    background: #12121f;
    color: #ddd;
    font: inherit;
    font-size: 0.9rem;
  }
  select:focus-visible, input:focus-visible, summary:focus-visible { outline: 2px solid #4fc3f7; outline-offset: 2px; }
  .checkbox { display: flex; align-items: center; gap: 0.35rem; min-height: 2.25rem; color: #ccc; font-size: 0.85rem; }
  .checkbox input { accent-color: #4fc3f7; }
  .video-actions a { display: inline-flex; align-items: center; text-decoration: none; }
  video {
    display: block;
    width: 100%;
    aspect-ratio: 16 / 9;
    margin-top: 1rem;
    border: 1px solid #333;
    border-radius: 8px;
    background: #12121f;
  }
  progress { display: block; width: 100%; margin-top: 1rem; accent-color: #4fc3f7; }
  p { margin: 0.75rem 0 0; color: #aaa; font-size: 0.85rem; }
  .error { color: #fca5a5; }
</style>
