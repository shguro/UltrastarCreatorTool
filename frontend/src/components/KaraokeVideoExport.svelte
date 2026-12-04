<script>
  import { onDestroy } from 'svelte';
  import { save as saveDialog } from '@tauri-apps/plugin-dialog';
  import { getKaraokeVideoStatus, getKaraokeVideoUrl, inTauriApp, saveKaraokeVideo, startKaraokeVideo } from '../services/api.js';
  import { currentStep } from '../stores/appStore.js';

  export let session;
  export let backgroundUrl = null;
  export let backgroundUploading = false;

  let highlight = 'syllables';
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

  $: useBackground = Boolean(backgroundUrl && includeBackground);
  $: busy = status.status === 'rendering';
  $: matching = status.highlight === highlight && status.use_background === useBackground;
  $: ready = status.status === 'ready' && matching;
  $: if (backgroundUrl !== undefined && !backgroundUploading) refresh();

  onDestroy(() => {
    active = false;
    clearTimeout(timer);
  });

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
    try {
      await startKaraokeVideo(session, { highlight, use_background: useBackground });
      if (active) await refresh();
    } catch (err) {
      if (!active) return;
      status = previous;
      error = err.message.replace(/^API error \d+: /, '');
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
    <label class="effect">
      Lyric effect
      <select bind:value={highlight} disabled={busy || saving}>
        <option value="syllables">Progressive fill by syllable</option>
        <option value="words">Highlight whole words</option>
        <option value="dot">Bouncing dot above each word</option>
      </select>
    </label>
    {#if backgroundUrl}
      <label class="checkbox"><input type="checkbox" bind:checked={includeBackground} disabled={busy || saving} /> Use song background</label>
    {/if}
  </div>

  <div class="video-actions">
    {#if status.has_instrumental === false}
      <button class="btn btn-secondary" on:click={() => currentStep.set(1)}>Go to Upload</button>
    {:else}
      <button class="btn btn-primary" on:click={render} disabled={busy || saving || backgroundUploading || status.has_instrumental == null}>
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

{#if status.has_instrumental === false}
  <p>Extract vocals in Upload to create the instrumental track.</p>
{/if}
{#if busy}
  <progress aria-label="Rendering karaoke video"></progress>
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
  .effect { display: grid; gap: 0.35rem; min-width: 0; color: #aaa; font-size: 0.8rem; }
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
  select:focus-visible, .checkbox input:focus-visible { outline: 2px solid #4fc3f7; outline-offset: 2px; }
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
