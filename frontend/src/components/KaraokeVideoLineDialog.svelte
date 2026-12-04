<script>
  import { onMount } from 'svelte';
  import KaraokeVideoLines from './KaraokeVideoLines.svelte';
  import { getKaraokeVideoLines, saveKaraokeVideoLines } from '../services/api.js';

  export let session;
  export let seconds;
  export let onClose;
  export let onPreview;

  let dialog;
  let project;
  let selected = '';
  let annotations = {};
  let loading = true;
  let saving = false;
  let error = '';

  onMount(() => {
    dialog.showModal();
    getKaraokeVideoLines(session).then(result => {
      project = result;
      annotations = result.annotations;
      const sorted = [...result.phrases].sort((a, b) => a.start - b.start);
      selected = sorted.find(phrase => phrase.end > seconds)?.id || sorted.at(-1)?.id || '';
    }).catch(err => { error = err.message; }).finally(() => { loading = false; });
  });

  async function save(previewAt = undefined) {
    saving = true;
    error = '';
    try {
      await saveKaraokeVideoLines(session, annotations);
      if (previewAt !== undefined) onPreview(previewAt);
      else dialog.close();
    } catch (err) {
      error = err.message;
    } finally {
      saving = false;
    }
  }
</script>

<dialog bind:this={dialog} on:close={onClose} on:cancel={event => { if (saving) event.preventDefault(); }}
        aria-labelledby="video-line-edits-title">
  <header>
    <h3 id="video-line-edits-title">Video lyric edits</h3>
    <button class="btn btn-secondary" on:click={() => dialog.close()} disabled={saving}>Close</button>
  </header>
  {#if loading}<p>Loading saved lyrics…</p>
  {:else if project?.phrases.length}
    <KaraokeVideoLines {project} bind:annotations bind:selected disabled={saving} expanded canPreview
      onSave={() => save()} onPreview={save} />
  {:else if !error}<p>Add timed lyrics in the editor first.</p>
  {/if}
  {#if error}<p class="error" role="alert">{error}</p>{/if}
</dialog>

<style>
  dialog { width: min(45rem, calc(100vw - 2rem)); max-height: 85vh; color: #ddd; border: 1px solid #444;
    border-radius: .75rem; background: #171722; padding: 1.25rem; }
  dialog::backdrop { background: #000a; }
  header { display: flex; justify-content: space-between; align-items: center; gap: .75rem; }
  h3 { margin: 0; }
  .error { color: #fca5a5; }
</style>
