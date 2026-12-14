<script lang="ts">
	import type { Goal } from '$lib/types';
	import {
		goalCategoryLabel,
		goalCurrentLabel,
		goalRemainingLabel,
		shortDate
	} from '$lib/progress';

	let {
		goal,
		compact = false,
		onDelete
	}: { goal: Goal; compact?: boolean; onDelete?: (goal: Goal) => void } = $props();

	const percent = $derived(Math.round(Math.max(0, Math.min(1, goal.progress)) * 100));
</script>

<div class="goal" class:compact class:achieved={goal.achieved}>
	<div class="goal-head">
		<div class="goal-title">
			<strong>{goal.title}</strong>
			<span class={`badge ${goal.category.toLowerCase()}`}>{goalCategoryLabel(goal.category)}</span>
		</div>
		{#if onDelete && goal.customGoalId !== null}
			<button type="button" class="remove" onclick={() => onDelete?.(goal)} aria-label="Remove goal">
				×
			</button>
		{/if}
	</div>
	<div
		class="bar"
		role="progressbar"
		aria-valuemin="0"
		aria-valuemax="100"
		aria-valuenow={percent}
		aria-label={goal.title}
	>
		<span style={`width:${percent}%`}></span>
	</div>
	<div class="goal-meta subtle">
		{#if goal.achieved}
			<span>Achieved {shortDate(goal.achievedAt)}</span>
		{:else}
			<span>{goalCurrentLabel(goal)}</span>
			<span>{goalRemainingLabel(goal)} · {percent}%</span>
		{/if}
	</div>
	{#if goal.note && !compact}
		<p class="note">“{goal.note}”</p>
	{/if}
</div>

<style>
	.goal {
		display: grid;
		gap: 0.35rem;
		padding: 0.6rem 0.7rem;
		border: 1px solid #1f2937;
		border-radius: 10px;
		background: #0b1220;
	}

	.goal.compact {
		padding: 0.45rem 0.55rem;
	}

	.goal-head {
		display: flex;
		justify-content: space-between;
		align-items: flex-start;
		gap: 0.5rem;
	}

	.goal-title {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.4rem;
	}

	.badge {
		font-size: 0.7rem;
		padding: 0.1rem 0.4rem;
		border-radius: 999px;
		border: 1px solid #334155;
		color: #cbd5e1;
		text-transform: uppercase;
		letter-spacing: 0.03em;
	}

	.badge.plate {
		border-color: #a16207;
		color: #facc15;
	}

	.badge.round_number {
		border-color: #1d4ed8;
		color: #93c5fd;
	}

	.badge.custom {
		border-color: #7c3aed;
		color: #c4b5fd;
	}

	.badge.workout_volume,
	.badge.lifetime_volume {
		border-color: #0e7490;
		color: #67e8f9;
	}

	.remove {
		padding: 0.05rem 0.4rem;
		line-height: 1;
		background: transparent;
		border-color: transparent;
		color: #94a3b8;
	}

	.bar {
		height: 0.5rem;
		border-radius: 999px;
		background: #1e293b;
		overflow: hidden;
	}

	.bar span {
		display: block;
		height: 100%;
		border-radius: 999px;
		background: linear-gradient(90deg, #2563eb, #22c55e);
		transition: width 0.4s ease;
	}

	.achieved .bar span {
		background: #22c55e;
	}

	.goal-meta {
		display: flex;
		justify-content: space-between;
		flex-wrap: wrap;
		gap: 0.35rem;
		font-size: 0.82rem;
	}

	.note {
		margin: 0;
		font-size: 0.85rem;
		color: #94a3b8;
		font-style: italic;
	}
</style>
