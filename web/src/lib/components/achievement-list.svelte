<script lang="ts">
	import type { Achievement } from '$lib/types';
	import { achievementIcon, shortDate } from '$lib/progress';

	let {
		items,
		showDate = false,
		compact = false
	}: { items: Achievement[]; showDate?: boolean; compact?: boolean } = $props();
</script>

<ul class="achievements" class:compact>
	{#each items as item (`${item.sessionId}:${item.key}`)}
		<li class={`kind-${item.kind.toLowerCase()}`}>
			<span class="icon" aria-hidden="true">{achievementIcon(item.kind)}</span>
			<div class="body">
				<strong>{item.title}</strong>
				{#if !compact}
					<span class="subtle detail">{item.detail}</span>
				{/if}
			</div>
			{#if showDate}
				<span class="subtle date">{shortDate(item.achievedAt)}</span>
			{/if}
		</li>
	{/each}
</ul>

<style>
	.achievements {
		list-style: none;
		margin: 0;
		padding: 0;
		display: grid;
		gap: 0.45rem;
	}

	li {
		display: grid;
		grid-template-columns: auto 1fr auto;
		align-items: center;
		gap: 0.6rem;
		padding: 0.5rem 0.65rem;
		border-radius: 10px;
		border: 1px solid #1f2937;
		background: #0b1220;
	}

	.compact li {
		padding: 0.3rem 0.5rem;
		gap: 0.45rem;
		font-size: 0.88rem;
	}

	li.kind-milestone_plate,
	li.kind-goal_completed {
		border-color: #a16207;
		background: linear-gradient(90deg, rgba(161, 98, 7, 0.22), #0b1220 70%);
	}

	li.kind-milestone_round,
	li.kind-milestone_lifetime_volume {
		border-color: #1d4ed8;
	}

	.icon {
		font-size: 1.25rem;
	}

	.compact .icon {
		font-size: 1rem;
	}

	.body {
		display: grid;
		gap: 0.1rem;
		min-width: 0;
	}

	.detail {
		font-size: 0.84rem;
	}

	.date {
		font-size: 0.8rem;
		white-space: nowrap;
	}
</style>
