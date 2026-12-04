<script>
  export let extras;
  export let variants;
  export let attachments;
  export let mix;
  export let mixes = [];
  export let useBackground = false;
  export let duet = false;
  export let working = false;
  export let onError;

  const mixLabels = { original: 'Original mix', instrumental: 'Instrumental', reduced: 'Quieter vocals', manual: 'Manual mix' };
  const fileLabels = { thumbnail: 'YouTube thumbnail (JPEG)', subtitles: 'Timed subtitles (SRT)', chapters: 'Chapters (TXT)' };

  async function setLogo(event) {
    const file = event.currentTarget.files?.[0];
    if (!file) return;
    let bitmap;
    try {
      bitmap = await createImageBitmap(file);
      const canvas = document.createElement('canvas');
      const scale = Math.min(1, 240 / Math.max(bitmap.width, bitmap.height));
      canvas.width = Math.max(1, Math.round(bitmap.width * scale));
      canvas.height = Math.max(1, Math.round(bitmap.height * scale));
      canvas.getContext('2d').drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      extras = { ...extras, logo: canvas.toDataURL('image/png') };
    } catch {
      onError('Choose a supported image for the channel logo.');
    } finally {
      bitmap?.close();
    }
  }
</script>

<details>
  <summary>Singing cues and section styles</summary>
  <fieldset disabled={working}>
    <label class="check"><input type="checkbox" bind:checked={extras.countdown} /> Count in before the first line and after long pauses</label>
    {#if extras.countdown || (extras.intro !== 'off' && extras.title_countdown)}
      <label>Countdown size <output>{extras.countdown_size} px</output>
        <input type="range" min="44" max="128" bind:value={extras.countdown_size} />
      </label>
    {/if}
    <label class="check"><input type="checkbox" bind:checked={extras.slide} /> Slide the next lyric line upward</label>
    <label class="check"><input type="checkbox" bind:checked={extras.pitch_guide} /> Show a pitch guide before singing</label>
    <label>Instrumental breaks
      <select bind:value={extras.pause}>
        <option value="off">Hide</option>
        <option value="label">Show a label</option>
        <option value="progress">Show a label and progress bar</option>
      </select>
    </label>
    {#if extras.countdown || extras.pause !== 'off'}
      <label>Minimum pause (seconds)<input type="number" min="4" max="30" bind:value={extras.pause_seconds} /></label>
    {/if}
    <label class="check"><input type="checkbox" bind:checked={extras.section_style} /> Style choruses separately</label>
    {#if extras.section_style}
      <label>Chorus accent <input type="color" bind:value={extras.chorus_color} /></label>
      <label>Chorus text size <output>{extras.chorus_size}%</output>
        <input type="range" min="80" max="125" bind:value={extras.chorus_size} />
      </label>
      <label>Chorus effect strength <output>{extras.chorus_strength}%</output>
        <input type="range" min="0" max="100" bind:value={extras.chorus_strength} />
      </label>
    {/if}
  </fieldset>
</details>

{#if duet}
  <details>
    <summary>Duet presentation</summary>
    <fieldset disabled={working}>
      <label>Visible voices
        <select bind:value={extras.duet}>
          <option value="both">Both singers (stacked lanes)</option>
          <option value="first">Singer 1 only</option>
          <option value="second">Singer 2 only</option>
        </select>
      </label>
      {#if extras.duet === 'both'}
        <label class="check"><input type="checkbox" bind:checked={extras.duet_swap} /> Put singer 2 on the upper row</label>
      {/if}
      <label class="check"><input type="checkbox" bind:checked={extras.singer_labels} /> Show singer names</label>
      <label class="check"><input type="checkbox" bind:checked={extras.duet_colors} /> Use a color per singer</label>
      {#if extras.duet_colors}
        <label>Singer 1 <input type="color" bind:value={extras.singer_one} /></label>
        <label>Singer 2 <input type="color" bind:value={extras.singer_two} /></label>
      {/if}
    </fieldset>
  </details>
{/if}

<details>
  <summary>Background readability, intro and credits</summary>
  <fieldset disabled={working}>
    {#if useBackground}
      <label>Dim background <output>{extras.dim}%</output>
        <input type="range" min="0" max="90" bind:value={extras.dim} />
      </label>
    {/if}
    <label class="check"><input type="checkbox" bind:checked={extras.gradient} /> Darken the area around the lyrics</label>
    <label>Title intro
      <select bind:value={extras.intro}>
        <option value="automatic">Use the instrumental intro</option>
        <option value="off">Off</option>
        <option value="custom">Set duration</option>
      </select>
    </label>
    {#if extras.intro === 'custom'}
      <label>Intro seconds <input type="number" min="1" max="15" bind:value={extras.intro_seconds} /></label>
    {/if}
    {#if extras.intro !== 'off'}
      <label class="check"><input type="checkbox" bind:checked={extras.intro_cover} /> Use song cover on the title card when available</label>
      <label class="check"><input type="checkbox" bind:checked={extras.title_countdown} /> Show seconds until the first sung line on the title card</label>
    {/if}
    <label>Outro seconds (0 = off) <input type="number" min="0" max="15" bind:value={extras.outro_seconds} /></label>
    <label>Channel name <input maxlength="100" bind:value={extras.brand} /></label>
    {#if extras.outro_seconds}
      <label>Credits <input maxlength="100" bind:value={extras.credits} /></label>
    {/if}
    <label>Channel logo <input type="file" accept="image/*" on:change={setLogo} /></label>
    {#if extras.logo}
      <img src={extras.logo} alt="Current channel logo" />
      <button class="btn btn-secondary" on:click={() => extras = { ...extras, logo: '' }}>Remove logo</button>
    {/if}
  </fieldset>
</details>

<details>
  <summary>Additional video versions and files</summary>
  <fieldset disabled={working}>
    {#each Object.entries(mixLabels) as [mode, label]}
      {#if mode !== mix && mixes.includes(mode)}
        <label class="check"><input type="checkbox" value={mode} bind:group={variants} /> {label}</label>
      {/if}
    {/each}
    {#each Object.entries(fileLabels) as [file, label]}
      <label class="check"><input type="checkbox" value={file} bind:group={attachments} /> {label}</label>
    {/each}
  </fieldset>
  {#if variants.includes('manual') && mix !== 'manual'}
    <p>The extra manual version uses the mix levels set under Manual mix.</p>
  {/if}
  {#if variants.some(mode => !mixes.includes(mode))}
    <p>Extra versions that need missing audio tracks: {variants.filter(mode => !mixes.includes(mode)).map(mode => mixLabels[mode]).join(', ')}.</p>
  {/if}
  {#if variants.length || attachments.length}
    <p>Additional versions and files are included in a ZIP. Chapters use the section markers in Video-only lyric edits.</p>
  {/if}
</details>

<style>
  details { margin-top: .9rem; padding-top: .75rem; border-top: 1px solid #333; }
  summary { cursor: pointer; color: #ccc; font-size: .85rem; }
  fieldset { display: flex; flex-wrap: wrap; align-items: flex-end; gap: .75rem 1rem; border: 0; margin: 0; padding: .8rem 0 0; }
  label { display: grid; gap: .35rem; color: #aaa; font-size: .8rem; }
  .check { display: flex; gap: .35rem; min-height: 2rem; align-items: center; color: #ccc; }
  select, input:not([type="checkbox"], [type="range"]) { color: #ddd; border: 1px solid #444; background: #12121f;
    border-radius: 6px; padding: .5rem; font: inherit; max-width: 100%; }
  input[type="number"] { width: 7rem; }
  input[type="checkbox"], input[type="range"] { accent-color: #4fc3f7; }
  img { max-width: 4rem; max-height: 3rem; object-fit: contain; }
  p { color: #aaa; font-size: .8rem; }
</style>
