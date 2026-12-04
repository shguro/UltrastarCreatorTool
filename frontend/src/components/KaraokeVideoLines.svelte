<script>
  export let project;
  export let annotations;
  export let selected;
  export let disabled = false;
  export let canPreview = false;
  export let onPreview;
  export let onSave;
  export let onChapters = undefined;
  export let chapters = '';
  export let expanded = false;

  $: ordered = [...(project?.phrases || [])].sort((a, b) => a.start - b.start);
  $: phrase = ordered.find(row => row.id === selected);
  $: row = annotations[phrase?.id] || {};

  function time(seconds) {
    const whole = Math.max(0, Math.floor(seconds));
    return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`;
  }

  function edit(changes) {
    annotations = { ...annotations, [phrase.id]: { ...row, ...changes } };
  }

  function toggleBreak(index) {
    const breaks = row.breaks || [];
    edit({ breaks: breaks.includes(index) ? breaks.filter(value => value !== index) : [...breaks, index].sort((a, b) => a - b) });
  }
</script>

{#if ordered.length}
  <details class="video-detail" open={expanded}>
    <summary>Video-only lyric edits and sections</summary>
    <fieldset disabled={disabled}>
      <label>Lyric line
        <select bind:value={selected}>
          <option value="">Choose a line</option>
          {#each ordered as item (item.id)}
            <option value={item.id}>{time(item.start)} {project.duet ? project.names[item.lane] + ' · ' : ''}{item.text}</option>
          {/each}
        </select>
      </label>
      {#if phrase}
        <p>Click a word to start a new video row there. Up to two breaks per line.</p>
        <div class="words">
          {#each phrase.words as word, index}
            {#if index === 0}<span>{word}</span>
            {:else}
              {@const marked = (row.breaks || []).includes(index)}
              <button class="btn {marked ? 'btn-primary' : 'btn-secondary'}" aria-pressed={marked}
                      disabled={!marked && (row.breaks || []).length === 2}
                      on:click={() => toggleBreak(index)}>{marked ? '↵ ' : ''}{word}</button>
            {/if}
          {/each}
        </div>
        <div class="fields">
          <label>Section from this line
            <select value={row.section || ''} on:change={event => edit({ section: event.currentTarget.value })}>
              <option value="">Continue previous section</option>
              <option value="verse">Verse</option>
              <option value="chorus">Chorus</option>
              <option value="bridge">Bridge</option>
              <option value="instrumental">Following an instrumental break</option>
            </select>
          </label>
          <label>Chapter or break label
            <input maxlength="80" value={row.label || ''} on:input={event => edit({ label: event.currentTarget.value })} />
          </label>
        </div>
        <div class="fields">
          <button class="btn btn-secondary" on:click={onSave}>Save video edits</button>
          <button class="btn btn-secondary" disabled={!canPreview} on:click={() => onPreview(Math.max(0, phrase.start - 3.2))}>Preview this line</button>
        </div>
      {/if}
      {#if onChapters}
        <div class="fields">
          <button class="btn btn-secondary" on:click={onChapters}>Show chapter timestamps</button>
        </div>
      {/if}
      {#if chapters}
        <label>YouTube chapter text
          <textarea readonly rows="4" value={chapters} on:focus={event => event.currentTarget.select()}></textarea>
        </label>
      {/if}
    </fieldset>
  </details>
{/if}

<style>
  .video-detail { border-top: 1px solid #333; margin-top: .9rem; padding-top: .75rem; }
  summary { color: #ccc; cursor: pointer; font-size: .85rem; }
  fieldset { display: grid; min-width: 0; gap: .75rem; border: 0; padding: .8rem 0 0; margin: 0; }
  label { display: grid; gap: .35rem; min-width: 0; color: #aaa; font-size: .8rem; }
  label select, label input, textarea { min-width: 0; max-width: 100%; color: #ddd; background: #12121f; border: 1px solid #444;
    border-radius: 6px; padding: .5rem; font: inherit; }
  .fields, .words { display: flex; flex-wrap: wrap; align-items: flex-end; gap: .55rem; }
  .words span { align-self: center; padding: 0 .4rem; }
  p { color: #aaa; font-size: .8rem; margin: 0; }
</style>
