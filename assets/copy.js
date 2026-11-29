// Copy buttons for code blocks (progressive enhancement: the page works without this script).
const ICONS = `
  <svg class="icon-copy" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>
  <svg class="icon-check" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg>`;

const timers = new WeakMap();
let lastMessage = '';

function report(button, ok) {
  const tip = button.nextElementSibling; // the role="status" bubble
  clearTimeout(timers.get(button));
  button.removeAttribute('data-copied');
  button.removeAttribute('data-failed');
  let message = ok ? 'Copied' : 'Copy failed';
  if (message === lastMessage) message += ' '; // so VoiceOver announces a repeat
  lastMessage = message;
  tip.textContent = '';
  void button.offsetWidth;
  button.setAttribute(ok ? 'data-copied' : 'data-failed', '');
  requestAnimationFrame(() => (tip.textContent = message));
  timers.set(button, setTimeout(() => {
    button.removeAttribute('data-copied');
    button.removeAttribute('data-failed');
    tip.textContent = '';
  }, 2000));
}

async function copy(button, target) {
  const text = target.innerText.trim();
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    report(button, true);
  } catch {
    report(button, false);
  }
}

// Add a button next to every code block.
document.querySelectorAll('.prose pre').forEach((pre, i) => {
  const code = pre.querySelector('code') ?? pre;
  if (!code.id) code.id = `code-${i + 1}`;
  const block = pre.closest('div.highlighter-rouge') ?? pre;
  block.classList.add('copyable');
  const wrapper = document.createElement('span');
  wrapper.className = 'copy';
  wrapper.innerHTML = `<button type="button" class="copy-button" command="--copy" commandfor="${code.id}" aria-label="Copy code example ${i + 1}">${ICONS}</button><span class="tip" role="status"></span>`;
  block.prepend(wrapper);
});

// Invoker Commands where supported; one click listener otherwise. Only one path is registered.
if ('CommandEvent' in window) {
  document.addEventListener('command', (event) => {
    if (event.command === '--copy') copy(event.source, event.target);
  }, true);
} else {
  document.addEventListener('click', (event) => {
    if (event.defaultPrevented) return;
    const button = event.target.closest('button[command="--copy"]');
    if (!button) return;
    const target = document.getElementById(button.getAttribute('commandfor'));
    if (target) copy(button, target);
  });
}
