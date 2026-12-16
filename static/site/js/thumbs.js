// Thumbs up/down on anything a tool produced. Up saves at once; down asks (optionally) why, because the reason is the useful part.
// Each .thumbs element carries data-tool, data-area, data-subject, data-ref. Saved through POST /app/feedback/.
(function () {
  var dialog = null, pending = null;
  var REASONS = ['Too expensive', "Doesn't fit my restaurant", "Won't sell here", 'Already on my menu', 'Not accurate', 'Not useful'];

  function token() { var el = document.querySelector('input[name=csrfmiddlewaretoken]'); return el ? el.value : ''; }
  function say(message, type) { if (window.Appertivo && window.Appertivo.toast) window.Appertivo.toast(message, {type: type || 'success'}); }

  function send(box, verdict, note) {
    var body = new URLSearchParams({tool: box.dataset.tool, area: box.dataset.area || '', subject: box.dataset.subject, ref: box.dataset.ref || '',
      verdict: verdict, note: note || '', csrfmiddlewaretoken: token()});
    return fetch('/app/feedback/', {method: 'POST', body: body, headers: {'X-Requested-With': 'fetch'}, credentials: 'same-origin'})
      .then(function (r) { if (!r.ok || r.redirected) throw new Error('failed');
        mark(box, verdict);
        if (box.dataset.tool === 'pricecheck') {
          box.parentElement.querySelector('[role=status]').textContent = verdict === 'up' ? 'Saved' : 'Flagged for review';
          return;
        }
        say(verdict === 'up' ? 'Noted. We will lean toward more like this.' : 'Noted. We will steer away from this.'); })
      .catch(function () { say('Could not save that. Try again.', 'error'); });
  }

  function mark(box, verdict) {
    box.querySelectorAll('.thumb').forEach(function (b) {
      var on = b.dataset.verdict === verdict;
      b.classList.toggle('is-on', on); b.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
  }

  function build() {
    dialog = document.createElement('dialog');
    dialog.className = 'thumbs-dialog';
    dialog.innerHTML = '<form method="dialog"><h2>What was off?</h2><p class="ft-hint">Optional. Your answer shapes what we suggest next.</p>' +
      '<div class="thumbs-reasons"></div><label class="ft-field"><span class="thumbs-subject"></span><textarea maxlength="300" rows="3" placeholder="In your words (optional)"></textarea></label>' +
      '<div class="thumbs-actions"><button class="button" value="cancel">Cancel</button><button class="button button-green" value="send">Send</button></div></form>';
    var box = dialog.querySelector('.thumbs-reasons');
    REASONS.forEach(function (text) {
      var chip = document.createElement('button'); chip.type = 'button'; chip.className = 'ft-chip'; chip.textContent = text;
      chip.addEventListener('click', function () { var t = dialog.querySelector('textarea'); t.value = t.value ? t.value + '; ' + text : text; });
      box.appendChild(chip);
    });
    dialog.addEventListener('close', function () {
      var note = dialog.querySelector('textarea').value.trim();
      if (pending && dialog.returnValue === 'send') send(pending, 'down', note);
      pending = null;
    });
    document.body.appendChild(dialog);
  }

  document.addEventListener('click', function (event) {
    var button = event.target.closest('.thumb');
    if (!button) return;
    var box = button.closest('.thumbs');
    if (box.dataset.tool === 'pricecheck') {
      if (box.dataset.saving) return;
      box.dataset.saving = '1';
      send(box, button.dataset.verdict).finally(function () { delete box.dataset.saving; });
      return;
    }
    if (button.dataset.verdict === 'up') { send(box, 'up'); return; }
    if (typeof HTMLDialogElement === 'undefined') { send(box, 'down'); return; }
    if (!dialog) build();
    pending = box;
    dialog.querySelector('textarea').value = '';
    dialog.querySelector('.thumbs-subject').textContent = box.dataset.subject;
    dialog.returnValue = '';
    dialog.showModal();
  });
})();
