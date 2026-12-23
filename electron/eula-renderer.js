// First-launch EULA screen: "I Agree" is enabled only once the box is checked;
// report the user's choice to the main process.
const accept = document.getElementById('accept');
const agree = document.getElementById('agree');
const note = document.getElementById('note');

// The dates of the versions being accepted (passed by main.js in the query string).
const dates = new URLSearchParams(location.search);
document.getElementById('terms-date').textContent = dates.get('terms') || '';
document.getElementById('eula-date').textContent = dates.get('eula') || '';
document.getElementById('privacy-date').textContent = dates.get('privacy') || '';

accept.addEventListener('change', () => {
  agree.disabled = !accept.checked;
  note.style.visibility = accept.checked ? 'hidden' : 'visible';
});
agree.addEventListener('click', () => {
  if (accept.checked) window.electronAPI.eulaDecision(true);
});
document.getElementById('decline').addEventListener('click', () => {
  window.electronAPI.eulaDecision(false);
});
