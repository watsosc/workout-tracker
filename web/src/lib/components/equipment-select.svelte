<script lang="ts">
	import type { ExerciseEquipmentType } from '$lib/types';
	import { EQUIPMENT_OPTIONS, equipmentLabel } from '$lib/equipment';

	/**
	 * `value` is the user's explicit choice (null = auto-detect).
	 * `detected` is what auto-detect resolved to, if known (shown in the Auto option).
	 */
	let {
		value,
		detected = null,
		disabled = false,
		compact = false,
		onchange
	}: {
		value: ExerciseEquipmentType | null;
		detected?: ExerciseEquipmentType | null;
		disabled?: boolean;
		compact?: boolean;
		onchange: (value: ExerciseEquipmentType | null) => void;
	} = $props();

	function handle(event: Event) {
		const raw = (event.currentTarget as HTMLSelectElement).value;
		onchange(raw === '' ? null : (raw as ExerciseEquipmentType));
	}
</script>

<select
	class:compact
	value={value ?? ''}
	{disabled}
	onchange={handle}
	title="Barbell lifts get plate milestones (135, 225, 315…)"
>
	<option value="">{detected ? `Auto (${equipmentLabel(detected)})` : 'Auto-detect'}</option>
	{#each EQUIPMENT_OPTIONS as option (option.value)}
		<option value={option.value}>{option.label}</option>
	{/each}
</select>

<style>
	select.compact {
		width: auto;
		padding: 0.2rem 0.35rem;
		font-size: 0.8rem;
	}
</style>
