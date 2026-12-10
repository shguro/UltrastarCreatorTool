<script>
  import InferenceStatus from './InferenceStatus.svelte';
  import { onDestroy, onMount, tick } from 'svelte';
  import KaraokeVideoOptions from './KaraokeVideoOptions.svelte';
  import KaraokeVideoLines from './KaraokeVideoLines.svelte';
  import { save as saveDialog } from '@tauri-apps/plugin-dialog';
  import { getKaraokeVideoStatus, getKaraokeVideoUrl, inTauriApp, previewKaraokeVideo, saveKaraokeVideo,
           startKaraokeVideo, getKaraokeBundleUrl, getKaraokeVideoLines, saveKaraokeVideoLines,
           getKaraokePresets, changeKaraokePreset, getKaraokeVideoChapters } from '../services/api.js';
  import { currentStep, karaokePreviewPosition } from '../stores/appStore.js';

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
  let active = true;
  let timer;
  let requestId = 0;
  let revision = 0;
  let initialized = false;
  let previewRequest;
  let sample = null;
  let extras = null;
  let variants = [];
  let attachments = [];
  let previewAt;
  let mobilePreview = false;
  let project = null;
  let annotations = {};
  let savedAnnotations = '{}';
  let selectedLine = '';
  let editsSaving = false;
  let presets = {};
  let presetId = '';
  let presetName = '';
  let presetSaving = false;
  let notice = '';
  let chapters = '';

  $: useBackground = Boolean(backgroundUrl && includeBackground);
  $: busy = status.status === 'rendering';
  $: working = busy || saving || editsSaving || presetSaving || !!previewRequest;
  $: mixAvailable = status.audio_mixes?.includes(mix) ?? false;
  $: hasVocalLevel = ['manual', 'reduced'].includes(mix) || variants.some(mode => ['manual', 'reduced'].includes(mode));
  $: hasBackingLevel = mix === 'manual' || variants.includes('manual');
  $: automaticPalette = useBackground ? status.recommended_palette || 'standard' : 'standard';
  $: selectedPreset = status.color_presets?.[palette === 'automatic' ? automaticPalette : palette];
  $: if (selectedPreset) applyColors(selectedPreset.colors);
  $: options = { highlight, mix, vocal_percent: vocalPercent, backing_percent: backingPercent,
    use_background: useBackground, palette, look, layout, extras,
    variants: variants.filter(mode => mode !== mix && status.audio_mixes?.includes(mode)).sort(),
    attachments: [...attachments].sort() };
  $: selectionKey = JSON.stringify([options, previewAt, annotations, useBackground ? backgroundUrl : null]);
  $: matching = status.highlight === highlight && status.use_background === useBackground
    && status.mix === mix && status.vocal_percent === options.vocal_percent
    && status.backing_percent === options.backing_percent
    && !!look && Object.keys(look).every(key => status.look?.[key] === look[key])
    && !!layout && Object.keys(layout).every(key => status.layout?.[key] === layout[key])
    && !!extras && Object.keys(extras).every(key => status.extras?.[key] === extras[key])
    && JSON.stringify(status.variants || []) === JSON.stringify(options.variants)
    && JSON.stringify(status.attachments || []) === JSON.stringify(options.attachments)
    && savedAnnotations === JSON.stringify(annotations);
  $: colorFields = [
    { key: 'lyrics', label: 'Lyrics' }, { key: 'upcoming', label: 'Next line' },
    { key: 'highlight', label: 'Highlight' },
    ...(highlight === 'pitch' ? [{ key: 'pitch_low', label: 'Low notes' }, { key: 'pitch_high', label: 'High notes' }] : []),
    ...(!useBackground ? [{ key: 'background', label: 'Background' }] : []),
  ];
  $: ready = status.status === 'ready' && matching;
  $: if (backgroundUrl !== undefined && !backgroundUploading) refresh();
  $: if (sample && sample.key !== selectionKey) clearSample();
  $: if (initialized && project && mixAvailable && extras && $karaokePreviewPosition?.session === session && !working) {
    const position = $karaokePreviewPosition.seconds;
    karaokePreviewPosition.set(null);
    selectedLine = [...project.phrases].sort((a, b) => a.start - b.start).find(line => line.end >= position + 1.6)?.id || '';
    previewFrom(position);
  }

  onMount(() => {
    getKaraokeVideoLines(session).then(result => {
      if (!active) return;
      project = result;
      annotations = result.annotations;
      savedAnnotations = JSON.stringify(annotations);
    }).catch(err => { if (active) error = err.message; });
    getKaraokePresets().then(result => { if (active) presets = result; })
      .catch(err => { if (active) error = err.message; });
  });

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
        extras = { ...current.default_extras, ...current.extras };
        variants = current.variants ?? [];
        attachments = current.attachments ?? [];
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
    clearSample();
    try {
      await persistEdits();
      await startKaraokeVideo(session, options);
      if (active) await refresh();
    } catch (err) {
      if (!active) return;
      status = previous;
      error = err.message.replace(/^API error \d+: /, '');
    }
  }

  async function preview() {
    clearSample();
    error = '';
    previewRequest = new AbortController();
    try {
      await persistEdits();
      await tick();
      const key = selectionKey;
      const clip = await previewKaraokeVideo(session, { ...options, preview_at: previewAt }, previewRequest.signal);
      if (active && key === selectionKey) sample = { url: URL.createObjectURL(clip), key };
    } catch (err) {
      if (active) error = err.message.replace(/^API error \d+: /, '');
    } finally {
      previewRequest = null;
    }
  }

  async function previewFrom(seconds) {
    previewAt = Math.round(seconds * 100) / 100;
    await preview();
  }

  async function persistEdits() {
    if (JSON.stringify(annotations) === savedAnnotations) return;
    const result = await saveKaraokeVideoLines(session, annotations);
    annotations = result;
    savedAnnotations = JSON.stringify(result);
  }

  async function saveEdits() {
    editsSaving = true;
    error = '';
    try {
      await persistEdits();
      await refresh();
      notice = 'Video lyric edits saved.';
    } catch (err) {
      error = err.message;
    } finally {
      editsSaving = false;
    }
  }

  async function showChapters() {
    editsSaving = true;
    error = '';
    try {
      await persistEdits();
      await refresh();
      chapters = (await getKaraokeVideoChapters(session, extras.duet)).text;
    } catch (err) {
      error = err.message;
    } finally {
      editsSaving = false;
    }
  }

  function loadPreset(id) {
    const preset = presets[id];
    if (!preset) {
      presetName = '';
      return;
    }
    presetName = preset.name;
    const data = preset.options;
    ({ highlight, mix, palette } = data);
    includeBackground = data.use_background;
    vocalPercent = data.vocal_percent;
    backingPercent = data.backing_percent;
    look = { ...status.default_look, ...data.look };
    layout = { ...status.default_layout, ...data.layout };
    extras = { ...status.default_extras, ...data.extras };
    variants = [...data.variants];
    attachments = [...data.attachments];
    notice = `Loaded “${preset.name}”.`;
    if (mix !== 'original' && !status.audio_mixes?.includes(mix)) notice += ' This song needs the corresponding audio tracks.';
  }

  async function storePreset(action) {
    const deleting = action === 'delete';
    if (deleting && !window.confirm(`Delete “${presets[presetId].name}”?`)) return;
    error = '';
    presetSaving = true;
    try {
      const result = await changeKaraokePreset({ id: action === 'create' ? null : presetId,
        name: presetName, delete: deleting, options: { ...options, use_background: includeBackground, variants } });
      presets = result.presets;
      presetId = deleting ? '' : result.id;
      if (deleting) presetName = '';
      notice = deleting ? 'Preset deleted.' : 'Preset saved.';
    } catch (err) {
      error = err.message;
    } finally {
      presetSaving = false;
    }
  }

  async function save(bundle = false) {
    saving = true;
    error = '';
    try {
      const path = await saveDialog({ defaultPath: bundle ? status.bundle : status.filename,
        filters: [bundle ? { name: 'ZIP archive', extensions: ['zip'] } : { name: 'MP4 video', extensions: ['mp4'] }] });
      if (!path || !active) return;
      await saveKaraokeVideo(session, path, bundle);
      notice = bundle ? 'Video package saved.' : 'MP4 saved.';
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
    {#if hasBackingLevel}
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
      <button class="btn btn-secondary" on:click={preview} disabled={working || backgroundUploading || !mixAvailable || !look || !layout || !extras}>
        {previewRequest ? 'Preparing preview…' : 'Preview clip'}
      </button>
      <button class="btn btn-primary" on:click={render} disabled={working || backgroundUploading || !mixAvailable || !look || !layout || !extras}>
        {busy ? 'Rendering…' : 'Render MP4'}
      </button>
    {/if}
    {#if ready}
      {#if inTauriApp}
        <button class="btn btn-secondary" on:click={() => save()} disabled={working}>Save MP4</button>
      {:else}
        <a class="btn btn-secondary" href={getKaraokeVideoUrl(session, true)} download={status.filename}>Download MP4</a>
      {/if}
      {#if status.bundle}
        {#if inTauriApp}
          <button class="btn btn-secondary" on:click={() => save(true)} disabled={working}>Save video package</button>
        {:else}
          <a class="btn btn-secondary" href={getKaraokeBundleUrl(session)} download={status.bundle}>Download video package</a>
        {/if}
      {/if}
    {/if}
  </div>
</div>

{#if extras}
  <details class="look-options" open>
    <summary>Saved video presets</summary>
    <div class="look-fields">
      <label class="field">Preset
        <select bind:value={presetId} on:change={event => loadPreset(event.currentTarget.value)} disabled={working}>
          <option value="">Choose a saved preset</option>
          {#each Object.entries(presets) as [id, preset] (id)}
            <option value={id}>{preset.name}</option>
          {/each}
        </select>
      </label>
      <label class="field">Preset name
        <input type="text" maxlength="60" bind:value={presetName} disabled={working} />
      </label>
      <button class="btn btn-secondary" disabled={working || !presetName.trim()} on:click={() => storePreset('create')}>Save as new</button>
      {#if presetId}
        <button class="btn btn-secondary" disabled={working || !presetName.trim()} on:click={() => storePreset('update')}>Update preset</button>
        <button class="btn btn-secondary" disabled={working} on:click={() => storePreset('delete')}>Delete preset</button>
      {/if}
    </div>
  </details>
  <details class="look-options">
    <summary>Preview position and screen size</summary>
    <div class="look-fields">
      <label class="field">Start preview at (seconds)
        <input type="number" step="0.1" min="0" placeholder="First lyric line" bind:value={previewAt} disabled={working} />
      </label>
      <label class="checkbox"><input type="checkbox" bind:checked={mobilePreview} /> Phone-width preview with safe area</label>
    </div>
  </details>
{/if}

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
      <label class="field level">
        <span>Word spacing <output>{layout.word_spacing}%</output></span>
        <input type="range" min="40" max="180" step="1" bind:value={layout.word_spacing} disabled={working} />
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

{#if extras}
  <KaraokeVideoOptions bind:extras bind:variants bind:attachments {mix} mixes={status.audio_mixes || []}
    {useBackground} duet={project?.duet} {working} onError={message => error = message} />
  <KaraokeVideoLines {project} bind:annotations bind:selected={selectedLine} disabled={working}
    canPreview={mixAvailable && !backgroundUploading} {chapters} onChapters={showChapters}
    onPreview={previewFrom} onSave={saveEdits} />
{/if}

{#if status.audio_mixes && !mixAvailable}
  <p>Add the original track or extract both stems in Upload.</p>
{/if}
{#if busy || previewRequest}
  <progress aria-label={busy ? 'Rendering karaoke video' : 'Preparing preview clip'}></progress>
  <InferenceStatus inference={{ stage: 'Video encoding (libx264)', device: 'CPU' }} />
{:else if sample}
  <p>Preview clip · up to 12 seconds</p>
  <div class:phone={mobilePreview} class="video-frame">
    <!-- Lyrics are rendered directly into the preview. -->
    <!-- svelte-ignore a11y-media-has-caption -->
    <video controls preload="metadata" src={sample.url} aria-label="Karaoke preview clip"></video>
  </div>
{:else if ready}
  <div class:phone={mobilePreview} class="video-frame">
    <!-- The karaoke lyrics are rendered in the video itself. -->
    <!-- svelte-ignore a11y-media-has-caption -->
    <video controls preload="metadata" src={`${getKaraokeVideoUrl(session)}?render=${revision}`} aria-label="Karaoke video preview"></video>
  </div>
{:else if status.status === 'outdated' || (status.status === 'ready' && !matching)}
  <p>Render again to include the latest edits or settings.</p>
{/if}
{#if error}<p class="error" role="alert">{error}</p>{/if}
{#if notice}<p role="status">{notice}</p>{/if}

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
  select, input[type="text"], input[type="number"] {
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
  .video-frame { position: relative; }
  .phone { max-width: 390px; margin-inline: auto; }
  .phone::after { content: ''; position: absolute; inset: 7% 7% 18%; border: 1px dashed #fff8; pointer-events: none; }
  p { margin: 0.75rem 0 0; color: #aaa; font-size: 0.85rem; }
  .error { color: #fca5a5; }
</style>
