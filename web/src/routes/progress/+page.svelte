<script lang="ts">
	import { onMount } from 'svelte';
	import AchievementList from '$lib/components/achievement-list.svelte';
	import GoalProgress from '$lib/components/goal-progress.svelte';
	import { pushToast } from '$lib/toast';
	import {
		createGoal,
		deleteGoal,
		fetchExercises,
		fetchProgressOverview,
		setExerciseEquipment,
		setExerciseWeightPerHand
	} from '$lib/workout-api';
	import EquipmentSelect from '$lib/components/equipment-select.svelte';
	import WeightModeSelect from '$lib/components/weight-mode-select.svelte';
	import { supportsWeightPerHand } from '$lib/equipment';
	import type {
		ExerciseEquipmentType,
		ExerciseOption,
		ExerciseRecord,
		Goal,
		GoalKind,
		ProgressOverview
	} from '$lib/types';
	import { formatAmount, shortDate, sortAchievementsByRecency } from '$lib/progress';
	import {
		convertKgToUnit,
		displayWeightFromKg,
		getPreferredWeightUnit,
		onWeightUnitChange,
		parsePositiveFloat,
		parsePositiveInt,
		type WeightUnit
	} from '$lib/ui';

	const LADDERS = ['PLATE', 'ROUND_NUMBER'] as const;

	let loading = $state(false);
	let saving = $state(false);
	let weightUnit = $state<WeightUnit>('lb');
	let overview = $state<ProgressOverview | null>(null);
	let exercises = $state<ExerciseOption[]>([]);
	let showAllWins = $state(false);

	let goalKind = $state<GoalKind>('LIFT_WEIGHT');
	let goalExerciseId = $state<number | null>(null);
	let goalTarget = $state('');
	let goalReps = $state('1');
	let goalNote = $state('');

	function weight(kg: number): string {
		return `${displayWeightFromKg(kg, weightUnit)} ${weightUnit}`;
	}

	function volume(kg: number): string {
		return `${Math.round(convertKgToUnit(kg, weightUnit)).toLocaleString()} ${weightUnit}`;
	}

	function activeGoals(): Goal[] {
		if (!overview) return [];
		return overview.goals
			.filter((g) => !g.achieved)
			.sort((a, b) => {
				if (a.source !== b.source) return a.source === 'CUSTOM' ? -1 : 1;
				return b.progress - a.progress;
			});
	}

	function completedCustomGoals(): Goal[] {
		if (!overview) return [];
		return overview.goals
			.filter((g) => g.achieved && g.source === 'CUSTOM')
			.sort((a, b) => (b.achievedAt ?? '').localeCompare(a.achievedAt ?? ''));
	}

	function goalOf(category: Goal['category']): Goal | undefined {
		return overview?.goals.find((g) => g.category === category && !g.achieved);
	}

	function ladder(record: ExerciseRecord, category: 'PLATE' | 'ROUND_NUMBER'): Goal[] {
		if (!overview) return [];
		const rungs = overview.goals
			.filter((g) => g.exerciseId === record.exerciseId && g.category === category)
			.sort((a, b) => a.targetValue - b.targetValue);
		const done = rungs.filter((g) => g.achieved);
		const next = rungs.filter((g) => !g.achieved);
		// Plates are rare enough to show them all; round numbers keep the most recent few.
		const keep = category === 'PLATE' ? done : done.slice(-3);
		return [...keep, ...next];
	}

	function trophyCount(): number {
		return overview?.goals.filter((g) => g.achieved).length ?? 0;
	}

	function recentWins() {
		return sortAchievementsByRecency(overview?.recentAchievements ?? []);
	}

	async function load() {
		const [data, exerciseRows] = await Promise.all([
			fetchProgressOverview(weightUnit),
			exercises.length ? Promise.resolve(exercises) : fetchExercises()
		]);
		overview = data;
		exercises = exerciseRows;
		if (goalExerciseId === null) {
			goalExerciseId = data.exerciseRecords[0]?.exerciseId ?? exerciseRows[0]?.id ?? null;
		}
	}

	async function guarded(action: () => Promise<void>) {
		saving = true;
		try {
			await action();
		} catch (error) {
			pushToast(error instanceof Error ? error.message : String(error), 'error');
		} finally {
			saving = false;
		}
	}

	async function onCreateGoal(event: SubmitEvent) {
		event.preventDefault();
		await guarded(async () => {
			const targetValue = parsePositiveFloat(goalTarget, 'Target');
			const targetReps = goalKind === 'LIFT_WEIGHT' ? parsePositiveInt(goalReps, 'Reps') : 1;
			if (goalKind === 'LIFT_WEIGHT' && goalExerciseId === null) {
				throw new Error('Pick an exercise');
			}
			const goal = await createGoal({
				kind: goalKind,
				targetValue,
				unit: weightUnit,
				exerciseId: goalKind === 'LIFT_WEIGHT' ? goalExerciseId : null,
				targetReps,
				note: goalNote.trim() || null
			});
			pushToast(`🎯 Goal set: ${goal.title}`, 'success');
			goalTarget = '';
			goalNote = '';
			await load();
		});
	}

	async function onDeleteGoal(goal: Goal) {
		if (goal.customGoalId === null) return;
		if (!window.confirm(`Remove goal "${goal.title}"?`)) return;
		await guarded(async () => {
			await deleteGoal(goal.customGoalId as number);
			pushToast('Goal removed', 'info');
			await load();
		});
	}

	async function onWeightModeChange(record: ExerciseRecord, perHand: boolean | null) {
		await guarded(async () => {
			const message = await setExerciseWeightPerHand(record.exerciseId, perHand);
			pushToast(message, 'success');
			await load();
		});
	}

	async function onEquipmentChange(record: ExerciseRecord, next: ExerciseEquipmentType | null) {
		await guarded(async () => {
			const message = await setExerciseEquipment(record.exerciseId, next);
			pushToast(message, 'success');
			await load();
		});
	}

	function suggestTarget() {
		// Pre-fill with the auto goal for the selected lift so custom goals start from something sane.
		if (!overview) return;
		if (goalKind === 'LIFT_WEIGHT') {
			const next = overview.goals
				.filter((g) => !g.achieved && g.exerciseId === goalExerciseId && g.unit === weightUnit)
				.sort((a, b) => a.targetValue - b.targetValue)[0];
			goalTarget = next ? String(next.targetValue) : '';
		} else {
			const category = goalKind === 'WORKOUT_VOLUME' ? 'WORKOUT_VOLUME' : 'LIFETIME_VOLUME';
			const next = goalOf(category);
			goalTarget = next ? String(next.targetValue) : '';
		}
	}

	onMount(() => {
		weightUnit = getPreferredWeightUnit();
		const off = onWeightUnitChange((unit) => {
			weightUnit = unit;
			void load();
		});

		(async () => {
			loading = true;
			try {
				await load();
				suggestTarget();
			} catch (error) {
				pushToast(error instanceof Error ? error.message : String(error), 'error');
			} finally {
				loading = false;
			}
		})();

		return off;
	});
</script>

<section class="card progress-page">
	<header class="page-head">
		<div>
			<h1>Progress</h1>
			<p class="subtle">Records, milestones and goals — all computed from your logged sets.</p>
		</div>
		{#if overview}
			<div class="trophy-pill" title="Milestones and goals achieved">🏆 {trophyCount()}</div>
		{/if}
	</header>

	{#if loading && !overview}
		<p class="subtle">Loading…</p>
	{:else if overview && overview.stats.totalWorkouts === 0}
		<p class="subtle">
			Finish your first workout and your records, milestones and auto-goals will show up here.
		</p>
	{/if}

	{#if overview && overview.stats.totalWorkouts > 0}
		{@const stats = overview.stats}
		{@const lifetimeGoal = goalOf('LIFETIME_VOLUME')}
		{@const workoutGoal = goalOf('WORKOUT_VOLUME')}
		<div class="tiles">
			<div class="tile highlight">
				<span class="subtle">Best workout ever</span>
				<strong class="big">{stats.bestWorkoutVolumeKg !== null ? volume(stats.bestWorkoutVolumeKg) : '—'}</strong>
				<span class="subtle small">
					{stats.bestWorkoutName ?? ''} · {shortDate(stats.bestWorkoutAt)}
				</span>
				{#if workoutGoal}
					<span class="small">Next: {formatAmount(workoutGoal.targetValue)} {workoutGoal.unit}</span>
				{/if}
			</div>
			<div class="tile">
				<span class="subtle">Lifetime lifted</span>
				<strong class="big">{volume(stats.lifetimeVolumeKg)}</strong>
				{#if lifetimeGoal}
					<div class="mini-bar"><span style={`width:${Math.round(lifetimeGoal.progress * 100)}%`}></span></div>
					<span class="subtle small">Next milestone {formatAmount(lifetimeGoal.targetValue)} {lifetimeGoal.unit}</span>
				{/if}
			</div>
			<div class="tile">
				<span class="subtle">Workouts</span>
				<strong class="big">{stats.totalWorkouts}</strong>
				<span class="subtle small">{stats.totalSets.toLocaleString()} sets · {stats.totalReps.toLocaleString()} reps</span>
			</div>
			<div class="tile">
				<span class="subtle">Wins, last 30 days</span>
				<strong class="big">{stats.achievementsLast30Days}</strong>
				<span class="subtle small">PRs, milestones & goals</span>
			</div>
		</div>
	{/if}
</section>

{#if overview && overview.stats.totalWorkouts > 0}
	<section class="card">
		<h2>Active goals</h2>
		<p class="subtle">
			Auto goals always point at your next round number and, on barbell lifts, your next full plate.
		</p>
		<div class="goal-grid">
			{#each activeGoals() as goal (goal.key)}
				<GoalProgress {goal} onDelete={onDeleteGoal} />
			{/each}
		</div>
	</section>
{/if}

<section class="card">
	<h2>Set your own goal</h2>
	<form class="goal-form" onsubmit={onCreateGoal}>
		<label>
			Type
			<select bind:value={goalKind} onchange={suggestTarget}>
				<option value="LIFT_WEIGHT">Lift a weight</option>
				<option value="WORKOUT_VOLUME">Workout volume</option>
				<option value="LIFETIME_VOLUME">Lifetime volume</option>
			</select>
		</label>
		{#if goalKind === 'LIFT_WEIGHT'}
			<label>
				Exercise
				<select bind:value={goalExerciseId} onchange={suggestTarget}>
					{#each exercises as ex (ex.id)}
						<option value={ex.id}>{ex.name}</option>
					{/each}
				</select>
			</label>
		{/if}
		<label>
			Target ({weightUnit})
			<input type="number" min="0" step={goalKind === 'LIFT_WEIGHT' ? 0.5 : 100} bind:value={goalTarget} required />
		</label>
		{#if goalKind === 'LIFT_WEIGHT'}
			<label>
				Reps
				<input type="number" min="1" max="100" step="1" bind:value={goalReps} required />
			</label>
		{/if}
		<label class="wide">
			Note (optional)
			<input type="text" maxlength="200" placeholder="e.g. Before summer" bind:value={goalNote} />
		</label>
		<button type="submit" class="primary" disabled={saving}>Add goal</button>
	</form>
</section>

{#if overview && overview.exerciseRecords.length > 0}
	<section class="card">
		<h2>Personal records</h2>
		<div class="records">
			{#each overview.exerciseRecords as record (record.exerciseId)}
				<article class="record">
					<header class="record-head">
						<h3>{record.exerciseName}</h3>
						<label class="equipment-picker">
							<span class="subtle">Equipment</span>
							<EquipmentSelect
								compact
								value={record.equipmentOverride}
								detected={record.equipmentAuto}
								disabled={saving}
								onchange={(next) => onEquipmentChange(record, next)}
							/>
						</label>
						{#if supportsWeightPerHand(record.equipment)}
							<label class="equipment-picker">
								<span class="subtle">Weight</span>
								<WeightModeSelect
									compact
									value={record.weightPerHandOverride}
									detected={record.weightPerHandAuto}
									disabled={saving}
									onchange={(next) => onWeightModeChange(record, next)}
								/>
							</label>
						{/if}
					</header>

					<dl class="record-stats">
						{#if record.heaviest}
							<div>
								<dt>Heaviest{record.weightPerHand ? ' (per hand)' : ''}</dt>
								<dd>{weight(record.heaviest.weightKg)} × {record.heaviest.reps}</dd>
								<dd class="subtle small">{shortDate(record.heaviest.achievedAt)}</dd>
							</div>
						{/if}
						{#if record.bestEstimated1rm}
							<div>
								<dt>Est. 1RM{record.weightPerHand ? ' (per hand)' : ''}</dt>
								<dd>{weight(record.bestEstimated1rm.valueKg)}</dd>
								<dd class="subtle small">
									{weight(record.bestEstimated1rm.weightKg)} × {record.bestEstimated1rm.reps}
								</dd>
							</div>
						{/if}
						{#if record.bestWorkoutVolume}
							<div>
								<dt>Best session</dt>
								<dd>{volume(record.bestWorkoutVolume.valueKg)}</dd>
								<dd class="subtle small">{shortDate(record.bestWorkoutVolume.achievedAt)}</dd>
							</div>
						{/if}
						<div>
							<dt>All-time</dt>
							<dd>{volume(record.totalVolumeKg)}</dd>
							<dd class="subtle small">{record.workoutCount} workouts · {record.totalReps} reps</dd>
						</div>
					</dl>

					{#if record.repMaxes.length > 0}
						<div class="rep-maxes">
							<span class="subtle small">Best for reps{record.weightPerHand ? ' (per hand)' : ''}</span>
							{#each record.repMaxes as rm (rm.reps)}
								<span class="chip">{rm.reps}RM <strong>{displayWeightFromKg(rm.weightKg, weightUnit)}</strong></span>
							{/each}
						</div>
					{/if}

					{#each LADDERS as category}
						{@const rungs = ladder(record, category)}
						{#if rungs.length > 0}
							<div class="ladder">
								<span class="subtle small">{category === 'PLATE' ? 'Plates' : 'Milestones'}</span>
								{#each rungs as rung (rung.key)}
									<span
										class="rung"
										class:done={rung.achieved}
										title={rung.achieved ? `${rung.title} — ${shortDate(rung.achievedAt)}` : `Next: ${rung.title}`}
									>
										{rung.achieved ? '✓' : '→'}
										{formatAmount(rung.targetValue)}
									</span>
								{/each}
							</div>
						{/if}
					{/each}
				</article>
			{/each}
		</div>
	</section>
{/if}

{#if overview && overview.recentAchievements.length > 0}
	<section class="card">
		<h2>Recent wins</h2>
		<AchievementList
			items={showAllWins ? recentWins() : recentWins().slice(0, 12)}
			showDate
		/>
		{#if overview.recentAchievements.length > 12}
			<button type="button" class="more" onclick={() => (showAllWins = !showAllWins)}>
				{showAllWins ? 'Show fewer' : `Show ${overview.recentAchievements.length - 12} more`}
			</button>
		{/if}
	</section>
{/if}

{#if completedCustomGoals().length > 0}
	<section class="card">
		<h2>Completed goals</h2>
		<div class="goal-grid">
			{#each completedCustomGoals() as goal (goal.key)}
				<GoalProgress {goal} onDelete={onDeleteGoal} />
			{/each}
		</div>
	</section>
{/if}

<style>
	.progress-page {
		display: grid;
		gap: 0.85rem;
	}

	.page-head {
		display: flex;
		justify-content: space-between;
		align-items: flex-start;
		gap: 1rem;
	}

	.page-head p {
		margin: 0;
	}

	.trophy-pill {
		padding: 0.35rem 0.7rem;
		border-radius: 0;
		border: 1px solid rgba(252, 238, 10, 0.55);
		background: rgba(252, 238, 10, 0.1);
		color: var(--yellow);
		font-weight: 700;
		white-space: nowrap;
	}

	h2 {
		margin: 0 0 0.3rem;
		font-size: 1.1rem;
	}

	h3 {
		margin: 0;
		font-size: 1rem;
	}

	.tiles {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
		gap: 0.6rem;
	}

	.tile {
		display: grid;
		gap: 0.2rem;
		align-content: start;
		padding: 0.7rem 0.8rem;
		border-radius: 0;
		border: 1px solid var(--line);
		background: var(--ink-2);
	}

	.tile.highlight {
		border-color: var(--cyan);
		background: linear-gradient(135deg, rgba(252, 238, 10, 0.2), var(--ink-2) 70%);
	}

	.big {
		font-size: 1.45rem;
	}

	.small {
		font-size: 0.8rem;
	}

	.mini-bar {
		height: 0.35rem;
		border-radius: 0;
		background: var(--panel-2);
		overflow: hidden;
		margin-top: 0.2rem;
	}

	.mini-bar span {
		display: block;
		height: 100%;
		background: linear-gradient(90deg, var(--yellow), var(--yellow));
	}

	.goal-grid {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
		gap: 0.55rem;
		margin-top: 0.5rem;
	}

	.goal-form {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
		gap: 0.6rem;
		align-items: end;
	}

	.goal-form .wide {
		grid-column: span 2;
	}

	.records {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
		gap: 0.65rem;
	}

	.record {
		display: grid;
		gap: 0.55rem;
		align-content: start;
		padding: 0.75rem;
		border-radius: 0;
		border: 1px solid var(--line);
		background: var(--ink-2);
	}

	.record-head {
		display: flex;
		flex-wrap: wrap;
		justify-content: space-between;
		align-items: center;
		gap: 0.5rem;
	}

	.equipment-picker {
		display: flex;
		align-items: center;
		gap: 0.35rem;
		font-size: 0.8rem;
		white-space: nowrap;
		overflow-wrap: normal;
		flex-shrink: 0;
	}

	.record-stats {
		display: grid;
		grid-template-columns: repeat(2, 1fr);
		gap: 0.5rem;
		margin: 0;
	}

	.record-stats div {
		display: grid;
		gap: 0.05rem;
	}

	dt {
		font-size: 0.75rem;
		color: var(--muted);
		text-transform: uppercase;
		letter-spacing: 0.03em;
	}

	dd {
		margin: 0;
		font-weight: 600;
	}

	dd.small {
		font-weight: 400;
	}

	.rep-maxes,
	.ladder {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 0.3rem;
	}

	.rep-maxes > .small,
	.ladder > .small {
		min-width: 5.5rem;
	}

	.chip,
	.rung {
		font-size: 0.78rem;
		padding: 0.12rem 0.45rem;
		border-radius: 0;
		border: 1px solid var(--line-2);
		color: var(--text-dim);
	}

	.rung {
		border-style: dashed;
		color: var(--cyan);
		border-color: var(--cyan);
	}

	.rung.done {
		border-style: solid;
		border-color: rgba(0, 240, 255, 0.4);
		background: rgba(0, 240, 255, 0.1);
		color: var(--cyan);
	}

	.more {
		margin-top: 0.5rem;
		justify-self: start;
	}

	@media (max-width: 760px) {
		.goal-form .wide {
			grid-column: auto;
		}

		.records {
			grid-template-columns: 1fr;
		}
	}
</style>
