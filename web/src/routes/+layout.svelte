<script lang="ts">
	import '$lib/theme.css';
	import { page } from '$app/state';
	import favicon from '$lib/assets/favicon.svg';
	import { removeToast, toasts } from '$lib/toast';

	let { children } = $props();

	const navItems = [
		{ href: '/workout', label: 'Workout' },
		{ href: '/plan', label: 'Plan' },
		{ href: '/progress', label: 'Progress' },
		{ href: '/analytics', label: 'Analytics' },
		{ href: '/history', label: 'History' },
		{ href: '/settings', label: 'Settings' }
	];

	function isActive(href: string): boolean {
		const pathname = page.url.pathname;
		if (href === '/') return pathname === '/';
		return pathname === href || pathname.startsWith(`${href}/`);
	}
</script>

<svelte:head>
	<link rel="icon" href={favicon} />
</svelte:head>

<div class="app-shell">
	<header class="topbar">
		<a class="brand" href="/workout">
			<span class="brand-kicker">// Night City Barbell Club</span>
			<span class="brand-name glitch">Workout Tracker</span>
		</a>
		<nav>
			{#each navItems as item}
				<a
					href={item.href}
					class:active={isActive(item.href)}
					aria-current={isActive(item.href) ? 'page' : undefined}
				>
					{item.label}
				</a>
			{/each}
		</nav>
	</header>

	<main class="content">
		{@render children()}
	</main>

	<div class="toast-stack" aria-live="polite" aria-atomic="true">
		{#each $toasts as toast (toast.id)}
			<div class={`toast ${toast.kind}`} role="status">
				<span>{toast.message}</span>
				<button type="button" class="toast-close" aria-label="Dismiss" onclick={() => removeToast(toast.id)}>
					×
				</button>
			</div>
		{/each}
	</div>
</div>

<style>
	.app-shell {
		min-height: 100vh;
	}

	.topbar {
		position: sticky;
		top: 0;
		z-index: 10;
		display: flex;
		justify-content: space-between;
		align-items: center;
		gap: 1rem;
		padding: 0.6rem 1rem;
		background: rgba(4, 4, 6, 0.9);
		backdrop-filter: blur(6px);
		border-bottom: 1px solid var(--line);
	}

	:global(body.session-active-workout) .topbar {
		display: none;
	}

	:global(body.session-active-workout) {
		overflow: hidden;
	}

	.brand {
		display: grid;
		gap: 0.1rem;
		text-decoration: none;
		color: var(--yellow);
	}

	.brand-kicker {
		font-family: var(--mono);
		font-size: 0.68rem;
		letter-spacing: 0.18em;
		text-transform: uppercase;
		color: var(--pink);
	}

	.brand-name {
		--glitch: 1px;
		font-family: var(--head);
		font-weight: 700;
		font-size: 1.3rem;
		line-height: 1;
		letter-spacing: 0.06em;
		text-transform: uppercase;
	}

	nav {
		display: flex;
		gap: 0.15rem;
		flex-wrap: wrap;
	}

	nav a {
		position: relative;
		font-family: var(--mono);
		font-size: 0.9rem;
		letter-spacing: 0.12em;
		text-transform: uppercase;
		color: var(--muted);
		text-decoration: none;
		padding: 0.5rem 0.7rem;
	}

	nav a:hover {
		color: var(--white);
	}

	nav a.active {
		color: var(--yellow);
	}

	/* Glowing bar under the current page, like the iOS tab bar. */
	nav a.active::after {
		content: '';
		position: absolute;
		left: 18%;
		right: 18%;
		bottom: -0.6rem;
		height: 3px;
		background: var(--yellow);
		box-shadow: 0 0 12px var(--yellow);
	}

	.content {
		max-width: 1100px;
		margin: 0 auto;
		padding: 1rem;
		display: grid;
		gap: 1rem;
	}

	.toast-stack {
		position: fixed;
		right: 1rem;
		bottom: 1rem;
		display: grid;
		gap: 0.55rem;
		z-index: 120;
		max-width: min(92vw, 420px);
	}

	.toast {
		--edge: var(--line-2);
		display: flex;
		justify-content: space-between;
		align-items: flex-start;
		gap: 0.6rem;
		padding: 0.68rem 0.78rem;
		border: 1px solid var(--edge);
		border-left: 3px solid var(--edge);
		background: var(--panel);
		font-family: var(--mono);
		font-size: 0.9rem;
		letter-spacing: 0.04em;
		clip-path: polygon(0 0, calc(100% - 10px) 0, 100% 10px, 100% 100%, 0 100%);
		box-shadow: 0 8px 20px rgba(0, 0, 0, 0.5);
	}

	.toast.success {
		--edge: var(--cyan);
		background: #061418;
	}

	.toast.error {
		--edge: var(--red);
		background: #1a0610;
	}

	.toast.info {
		--edge: var(--yellow);
		background: #16150a;
	}

	.toast-close {
		padding: 0.1rem 0.35rem;
		line-height: 1;
		font-size: 1rem;
		background: transparent;
		border: 0;
		color: var(--muted);
		clip-path: none;
	}

	@media (max-width: 760px) {
		.topbar {
			position: static;
			padding: 0.65rem 0.75rem 0.4rem;
			flex-direction: column;
			align-items: stretch;
			gap: 0.45rem;
		}

		nav {
			flex-wrap: nowrap;
			overflow-x: auto;
			padding-bottom: 0.55rem;
			scrollbar-width: none;
		}

		nav {
			justify-content: space-between;
		}

		nav a {
			white-space: nowrap;
			font-size: 0.78rem;
			letter-spacing: 0.06em;
			padding: 0.4rem 0.3rem;
		}

		nav a.active::after {
			bottom: -0.25rem;
		}

		.content {
			padding: 0.75rem;
			gap: 0.75rem;
		}

		:global(.card) {
			padding: 0.85rem;
		}
	}
</style>
