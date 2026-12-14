<script lang="ts">
	/**
	 * How a dumbbell/kettlebell weight is logged.
	 * `value` is the user's explicit choice (null = default for the exercise); `detected` is that default.
	 */
	let {
		value,
		detected,
		disabled = false,
		compact = false,
		onchange
	}: {
		value: boolean | null;
		detected: boolean;
		disabled?: boolean;
		compact?: boolean;
		onchange: (value: boolean | null) => void;
	} = $props();

	const label = (perHand: boolean) => (perHand ? 'Per hand ×2' : 'Total');

	function handle(event: Event) {
		const raw = (event.currentTarget as HTMLSelectElement).value;
		onchange(raw === '' ? null : raw === 'per-hand');
	}
</script>

<select
	class:compact
	value={value === null ? '' : value ? 'per-hand' : 'total'}
	{disabled}
	onchange={handle}
	title="Per hand: the weight of each dumbbell, so volume counts both. Total: one implement (e.g. goblet squat)."
>
	<option value="">Auto ({detected ? 'per hand' : 'total'})</option>
	<option value="per-hand">{label(true)}</option>
	<option value="total">{label(false)}</option>
</select>

<style>
	select.compact {
		width: auto;
		padding: 0.2rem 0.35rem;
		font-size: 0.8rem;
	}
</style>
