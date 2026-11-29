// Plays the example conversation once, and offers a Replay button.
// Without JavaScript, or with reduced motion, the conversation is simply shown in full.
const chat = document.getElementById('chat');
const replay = document.querySelector('.replay');
const motionOK = matchMedia('(prefers-reduced-motion: no-preference)');

function play() {
  chat.classList.remove('play');
  void chat.offsetWidth; // restart the CSS animations
  chat.classList.add('play');
}

function sync() {
  replay.hidden = !motionOK.matches; // nothing to replay when motion is reduced
}

if (chat && replay) {
  sync();
  motionOK.addEventListener('change', sync);
  replay.addEventListener('click', play);
  play();
}
