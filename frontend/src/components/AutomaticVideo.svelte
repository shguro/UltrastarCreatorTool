<script>
  import InferenceStatus from './InferenceStatus.svelte';
  import { onMount } from 'svelte';
  import { SUPPORTED_LANGUAGES, languageName } from '../lib/languages';
  import { inTauriApp } from '../services/api.js';

  const base = `${inTauriApp ? 'http://localhost:8001' : ''}/api/automatic-video`;
  const lastJob = 'ultrastar-automatic-job';
  const stages = [
    ['import', 'Audio'], ['vocals', 'Vocals'], ['lyrics', 'Lyrics'], ['chart', 'Chart'], ['video', 'Video'],
  ];
  const chartSteps = { tempo: 'Detecting tempo', pitch: 'Detecting pitch', align: 'Aligning lyrics',
    notes: 'Finding notes', write: 'Writing the chart' };

  let url = '';
  let audio;
  let image;
  let language = '';
  let canChooseLanguage = false;
  let preset = '';
  let presets = {};
  let palettes = {};
  let mix = '';
  let palette = '';
  let highlight = '';
  let job = null;
  let jobId = '';
  let submitting = false;
  let polling = false;
  let error = '';
  let presetError = '';
  let autoDownload = false;

  $: active = Boolean(jobId && (!job || !['ready', 'error'].includes(job.phase)));
  $: stageIndex = job?.phase === 'ready' ? stages.length : stages.findIndex(([key]) => key === job?.phase);
  $: downloadUrl = `${base}/jobs/${jobId}/download`;

  async function request(path, options) {
    const response = await fetch(`${base}${path}`, { cache: 'no-store', ...options });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Could not reach the video service.');
    return data;
  }

  onMount(() => {
    request('/presets').then(result => {
      presets = result.presets;
      palettes = result.palettes;
      canChooseLanguage = Boolean(result.language_selection);
    }).catch(() => {
      presetError = 'Saved presets could not be loaded.';
    });
    jobId = localStorage.getItem(lastJob) || '';
    refresh();
    const timer = setInterval(refresh, 2000);
    return () => clearInterval(timer);
  });

  async function refresh() {
    if (!jobId || polling || ['ready', 'error'].includes(job?.phase)) return;
    polling = true;
    const id = jobId;
    try {
      const current = await request(`/jobs/${id}`);
      if (id !== jobId) return;
      job = current;
      error = '';
      if (job.phase === 'ready' && autoDownload && !document.hidden) {
        autoDownload = false;
        const link = document.createElement('a');
        link.href = `${base}/jobs/${id}/download`;
        link.download = job.filename;
        document.body.append(link);
        link.click();
        link.remove();
      }
    } catch (e) {
      if (id === jobId) {
        if (e.message === 'Video job not found.') {
          job = { phase: 'error', message: e.message };
          localStorage.removeItem(lastJob);
        } else error = 'Connection interrupted. Checking again…';
      }
    } finally {
      polling = false;
    }
  }

  async function start() {
    const form = new FormData();
    if (url.trim()) form.set('url', url.trim());
    if (audio) form.set('audio', audio);
    if (image) form.set('image', image);
    form.set('preset', preset);
    if (canChooseLanguage && language) form.set('language', language);
    if (mix) form.set('mix', mix);
    if (palette) form.set('palette', palette);
    if (highlight) form.set('highlight', highlight);
    error = '';
    submitting = true;
    try {
      job = await request('/jobs', { method: 'POST', body: form, headers: { 'X-Ultrastar-Automatic': '1' } });
      jobId = job.id;
      autoDownload = true;
      localStorage.setItem(lastJob, jobId);
    } catch (e) {
      error = e.message;
    } finally {
      submitting = false;
    }
  }

  function reset() {
    job = null;
    jobId = '';
    error = '';
    url = '';
    audio = undefined;
    image = undefined;
    localStorage.removeItem(lastJob);
  }
</script>

<main>
  <header>
    <p class="brand">Ultrastar Creator Tool</p>
    <h1>Automatic karaoke video</h1>
  </header>

  {#if !jobId}
    <form on:submit|preventDefault={start}>
      <label>
        YouTube link
        <input type="url" inputmode="url" placeholder="https://www.youtube.com/watch?v=…" bind:value={url}
          disabled={submitting || !!audio} />
      </label>
      <label>
        Or choose an audio file
        <input type="file" accept="audio/*,.mp3,.wav,.m4a,.flac,.ogg" disabled={submitting || !!url.trim()}
          on:change={event => audio = event.currentTarget.files[0]} />
      </label>
      {#if canChooseLanguage}
        <label>
          Song language
          <select bind:value={language} disabled={submitting}>
            <option value="">Automatic</option>
            {#each SUPPORTED_LANGUAGES as { code, label } (code)}
              <option value={code}>{label}</option>
            {/each}
          </select>
        </label>
      {/if}
      <label>
        Video preset
        <select bind:value={preset} disabled={submitting} on:change={() => { mix = ''; palette = ''; highlight = ''; }}>
          <option value="">Standard karaoke</option>
          {#each Object.entries(presets) as [id, name] (id)}
            <option value={id}>{name}</option>
          {/each}
        </select>
      </label>
      {#if presetError}<p class="muted">{presetError}</p>{/if}
      <details>
        <summary>Adjust preset for this video</summary>
        <label>Audio mix
          <select bind:value={mix} disabled={submitting}>
            <option value="">Use preset setting</option>
            <option value="instrumental">Instrumental</option>
            <option value="original">Original mix</option>
            <option value="reduced">Quieter vocals</option>
            <option value="manual">Manual mix from preset</option>
          </select>
        </label>
        <label>Colors
          <select bind:value={palette} disabled={submitting}>
            <option value="">Use preset setting</option>
            <option value="automatic">Automatic</option>
            {#each Object.entries(palettes) as [id, name] (id)}
              <option value={id}>{name}</option>
            {/each}
          </select>
        </label>
        <label>Lyrics effect
          <select bind:value={highlight} disabled={submitting}>
            <option value="">Use preset setting</option>
            <option value="syllables">Progressive syllables</option>
            <option value="words">Whole words</option>
            <option value="dot">Bouncing dot</option>
            <option value="pitch">Pitch glow and bouncing ball</option>
          </select>
        </label>
      </details>
      <label>
        Background image <span class="muted">(optional)</span>
        <input type="file" accept="image/jpeg,image/png,image/webp" disabled={submitting}
          on:change={event => image = event.currentTarget.files[0]} />
      </label>
      <button class="primary" disabled={submitting || (!url.trim() && !audio)}>
        {submitting ? 'Sending…' : 'Create video'}
      </button>
    </form>
  {:else}
    <section aria-label="Video job">
      {#if job?.title}<h2>{job.title}</h2><p class="muted artist">{job.artist}</p>{/if}
      <ol aria-label="Processing stages">
        {#each stages as [key, name], index (key)}
          <li class:complete={index < stageIndex} class:current={index === stageIndex}
            aria-current={index === stageIndex ? 'step' : undefined}>{name}</li>
        {/each}
      </ol>
      <p role="status">{chartSteps[job?.step] || job?.message || 'Restoring your video job…'}</p>
      {#if job?.phase !== 'error'}<InferenceStatus inference={job?.inference} />{/if}
      {#if job?.lyrics_source}<p class="muted">Lyrics from {job.lyrics_source} · {languageName(job.language)}</p>{/if}
      {#if active}
        {#if Number.isFinite(job?.percent)}
          <progress value={job.percent} max="100" aria-label="Current step progress"></progress>
        {:else}
          <progress aria-label="Processing"></progress>
        {/if}
      {:else if job?.phase === 'ready'}
        <a class="primary" href={downloadUrl} download={job.filename}>Download MP4</a>
        {#if job.bundle}<a class="secondary" href={`${downloadUrl}?bundle=true`}>Download ZIP bundle</a>{/if}
      {/if}
      {#if !active}<button class="secondary" on:click={reset}>New video</button>{/if}
    </section>
  {/if}
  {#if error}<p class="error" role="alert">{error}</p>{/if}
</main>

<style>
  :global(body) { margin: 0; background: #101619; color: #eef4f1; font-family: system-ui, sans-serif; }
  main { max-width: 33rem; margin: 0 auto; padding: 2rem 1rem 3rem; }
  header { margin-bottom: 1.5rem; }
  .brand { margin: 0 0 .45rem; color: #a4d3c4; font-size: .9rem; }
  h1 { margin: 0; font-size: clamp(1.7rem, 7vw, 2.45rem); line-height: 1.12; }
  h2 { margin: 0; overflow-wrap: anywhere; }
  form, section { display: grid; gap: 1rem; padding: 1.2rem; background: #1b2428; border: 1px solid #35454b; border-radius: .9rem; }
  label { display: block; font-weight: 600; }
  details { border: 1px solid #35454b; border-radius: .55rem; padding: .7rem; }
  details label { margin-top: .75rem; }
  summary { cursor: pointer; }
  input, select { box-sizing: border-box; display: block; width: 100%; margin-top: .45rem; }
  input, select, button, .primary, .secondary { min-height: 2.8rem; border-radius: .55rem; font: inherit; }
  input, select { padding: .6rem; color: #eef4f1; background: #101619; border: 1px solid #5b6d74; }
  .muted { color: #c1ccc8; font-weight: 400; }
  .artist { margin-top: -.65rem; }
  .primary, .secondary { display: grid; place-items: center; padding: .5rem .85rem; text-decoration: none; text-align: center; cursor: pointer; }
  .primary { border: 1px solid transparent; background: #a4ebd0; color: #10251c; font-weight: 750; }
  .secondary { color: #eef4f1; background: #263638; border: 1px solid #647a7a; }
  button:disabled { opacity: .5; cursor: default; }
  :focus-visible { outline: 2px solid #c3fff1; outline-offset: 3px; }
  ol { padding: 0; margin: 0; display: flex; flex-wrap: wrap; gap: .45rem; list-style: none; }
  li { border-radius: .35rem; padding: .35rem .5rem; background: #101619; color: #b7c8c0; font-size: .81rem; }
  li.complete { color: #a4ebd0; }
  li.current { color: #10251c; background: #a4ebd0; }
  p { margin: 0; }
  progress { width: 100%; accent-color: #a4ebd0; }
  .error { margin-top: 1rem; color: #ffcbbc; }
</style>
