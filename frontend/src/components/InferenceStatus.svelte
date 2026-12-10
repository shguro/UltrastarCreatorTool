<script>
  export let inference = null;
</script>

{#if inference?.device}
  <div class="inference-status" role="status">{inference.stage} · {inference.device}</div>
{/if}

<style>
  .inference-status { font-size: 0.85rem; margin-block: 0.4rem; overflow-wrap: anywhere; }
</style>
