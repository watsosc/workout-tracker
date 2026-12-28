<script lang="ts">
	import { onMount } from 'svelte';
	import type { CatalogExercise, KnownExercise } from '$lib/types';
	import {
		browseExercises,
		CUSTOM_STRAVA_NAME,
		describeExerciseName,
		searchExercises,
		type ExerciseChoice
	} from '$lib/exercise-search';
	import { loadExerciseCatalog, loadKnownExercises } from '$lib/exercise-options';

	/**
	 * Exercise name input with search over your exercises and Strava's catalog. Any text is
	 * allowed (a custom exercise); the line under the input says how it will appear on Strava.
	 */
	let {
		value = $bindable(''),
		placeholder = 'Search exercises',
		disabled = false,
		autofocus = false,
		inline = false,
		showHint = false,
		id = undefined,
		onchange = undefined,
		onenter = undefined,
		onescape = undefined
	}: {
		value?: string;
		placeholder?: string;
		disabled?: boolean;
		autofocus?: boolean;
		/** Show suggestions in the page flow instead of floating (for scrolling modals). */
		inline?: boolean;
		/** Line under the input saying how the name appears on Strava. Off by default so the
		 * field lines up with its neighbours in form grids; it's always the input's tooltip. */
		showHint?: boolean;
		id?: string;
		/** Called whenever the name changes (typed or picked). */
		onchange?: (value: string) => void;
		/** Enter pressed with no suggestion highlighted. */
		onenter?: (event: KeyboardEvent) => void;
		/** Escape pressed with the suggestion list closed. */
		onescape?: () => void;
	} = $props();

	let known = $state<KnownExercise[]>([]);
	let catalog = $state<CatalogExercise[]>([]);
	let open = $state(false);
	let active = $state(-1);
	let list = $state<HTMLUListElement | null>(null);
	let input = $state<HTMLInputElement | null>(null);
	const listId = `exercise-options-${Math.random().toString(36).slice(2, 10)}`;

	function refreshKnown() {
		loadKnownExercises()
			.then((rows) => (known = rows))
			.catch(() => {});
	}

	onMount(() => {
		loadExerciseCatalog()
			.then((rows) => (catalog = rows))
			.catch(() => {});
		refreshKnown();
		// The `autofocus` attribute isn't honoured for inputs added after page load (dialogs).
		if (autofocus) input?.focus();
	});

	type IndexedGroup = { title: string; start: number; choices: ExerciseChoice[] };

	const groups = $derived.by((): IndexedGroup[] => {
		const raw = value.trim()
			? [{ title: '', choices: searchExercises(value, known, catalog) }]
			: browseExercises(known, catalog);
		let start = 0;
		return raw.map((group) => {
			const indexed = { ...group, start };
			start += group.choices.length;
			return indexed;
		});
	});
	const flat = $derived(groups.flatMap((g) => g.choices));
	const hint = $derived(describeExerciseName(value, known, catalog));

	function setValue(next: string) {
		value = next;
		onchange?.(next);
	}

	function choose(choice: ExerciseChoice) {
		setValue(choice.name);
		open = false;
		active = -1;
	}

	function highlight(index: number) {
		active = index;
		list?.querySelector(`[data-index="${index}"]`)?.scrollIntoView({ block: 'nearest' });
	}

	function onKeydown(event: KeyboardEvent) {
		if (event.key === 'ArrowDown') {
			event.preventDefault();
			open = true;
			highlight(Math.min(flat.length - 1, active + 1));
		} else if (event.key === 'ArrowUp') {
			event.preventDefault();
			highlight(Math.max(-1, active - 1));
		} else if (event.key === 'Enter') {
			if (open && active >= 0 && flat[active]) {
				event.preventDefault(); // pick, don't submit the surrounding form yet
				choose(flat[active]);
			} else {
				open = false;
				onenter?.(event);
			}
		} else if (event.key === 'Escape') {
			if (open) {
				event.preventDefault();
				event.stopPropagation();
				open = false;
				active = -1;
			} else {
				onescape?.();
			}
		}
	}
</script>

<div class="exercise-picker">
	<div class="field">
		<!-- svelte-ignore a11y_autofocus -->
		<input
			bind:this={input}
			{id}
			role="combobox"
			aria-expanded={open}
			aria-controls={listId}
			aria-autocomplete="list"
			aria-activedescendant={active >= 0 ? `${listId}-${active}` : undefined}
			autocomplete="off"
			title={hint ?? undefined}
			{placeholder}
			{disabled}
			{autofocus}
			{value}
			oninput={(e) => {
				setValue(e.currentTarget.value);
				open = true;
				active = -1;
			}}
			onfocus={() => {
				open = true;
				refreshKnown(); // cached; picks up exercises created since (after invalidation)
			}}
			onblur={() => {
				open = false;
				active = -1;
			}}
			onkeydown={onKeydown}
		/>
		{#if open && !disabled && flat.length > 0}
			<!-- Keep focus in the input while clicking an option. -->
			<ul
				id={listId}
				role="listbox"
				class="options"
				class:inline
				bind:this={list}
				onmousedown={(e) => e.preventDefault()}
			>
				{#each groups as group (group.title + group.start)}
					{#if group.title}
						<li class="group" role="presentation">{group.title}</li>
					{/if}
					{#each group.choices as choice, i (choice.kind + choice.name)}
						{@const index = group.start + i}
						<!-- svelte-ignore a11y_click_events_have_key_events (keyboard handled on the input) -->
						<li
							id={`${listId}-${index}`}
							data-index={index}
							role="option"
							aria-label={choice.kind === 'custom' ? `Add custom “${choice.name}”` : choice.name}
							aria-selected={index === active}
							class:active={index === active}
							class:custom={choice.kind === 'custom'}
							onclick={() => choose(choice)}
							onmousemove={() => (active = index)}
						>
							{#if choice.kind === 'custom'}
								<span class="name">Add custom “{choice.name}”</span>
								<span class="meta">Strava: {CUSTOM_STRAVA_NAME}</span>
							{:else}
								<span class="name">{choice.name}</span>
								{#if choice.kind === 'known' && choice.label}
									<span class="meta">Strava: {choice.label}</span>
								{:else if choice.category}
									<span class="meta">{choice.category}</span>
								{/if}
							{/if}
						</li>
					{/each}
				{/each}
			</ul>
		{/if}
	</div>
	{#if showHint && hint}
		<span class="hint">{hint}</span>
	{/if}
</div>

<style>
	.exercise-picker {
		position: relative;
		display: grid;
		gap: 0.25rem;
		min-width: 0;
	}

	.field {
		position: relative;
		min-width: 0;
	}

	/* Suggestions: names in the headline face, Strava category/label in mono caps (as on iOS).
	   Explicit fonts so it looks the same inside a <label> (which is mono caps). */
	.options {
		position: absolute;
		top: calc(100% + 2px);
		left: 0;
		/* Wider than a narrow grid column (overlapping its neighbours) so names fit. */
		width: max(100%, min(22rem, calc(100vw - 2rem)));
		z-index: 60;
		max-height: 320px;
		overflow-y: auto;
		margin: 0;
		padding: 0.25rem 0;
		list-style: none;
		background: var(--ink-2);
		border: 1px solid var(--line-2);
		border-top: 2px solid var(--yellow);
		box-shadow: 0 12px 28px rgba(0, 0, 0, 0.6);
		font-family: var(--head);
		font-size: 1rem;
		letter-spacing: normal;
		text-transform: none;
		color: var(--white);
	}

	.options.inline {
		position: static;
		width: auto;
		margin-top: 0.25rem;
		max-height: 240px;
		box-shadow: none;
	}

	.group {
		padding: 0.5rem 0.6rem 0.2rem;
		font-family: var(--mono);
		font-size: 0.72rem;
		letter-spacing: 0.16em;
		text-transform: uppercase;
		color: var(--pink);
	}

	.group::before {
		content: '// ';
	}

	/* Two lines: the full name, then its Strava category/name smaller and muted. */
	li[role='option'] {
		display: grid;
		gap: 0.1rem;
		padding: 0.4rem 0.6rem;
		border-left: 2px solid transparent;
		cursor: pointer;
	}

	li[role='option'].active {
		background: var(--panel-2);
		border-left-color: var(--yellow);
	}

	li.custom .name {
		color: var(--cyan);
	}

	.name {
		min-width: 0;
		overflow-wrap: anywhere;
		line-height: 1.25;
	}

	.meta {
		min-width: 0;
		overflow-wrap: anywhere;
		font-family: var(--mono);
		font-size: 0.72rem;
		letter-spacing: 0.08em;
		text-transform: uppercase;
		color: var(--muted);
		line-height: 1.2;
	}

	.hint {
		font-family: var(--mono);
		font-size: 0.74rem;
		letter-spacing: 0.08em;
		text-transform: uppercase;
		color: var(--muted);
		min-height: 1rem;
	}
</style>
