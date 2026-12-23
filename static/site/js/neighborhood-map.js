(function () {
  function init() {
    var root = document.getElementById('nb-map');
    if (!root || !window.L) return;

    var pins = Array.prototype.slice.call(root.querySelectorAll('.nb-pin[data-lat][data-lng]'));
    if (!pins.length) return;

    var map = window.L.map(root, {
      zoomControl: true,
      scrollWheelZoom: false,
      attributionControl: true,
      tap: true,
    });

    // Standard OpenStreetMap tiles are free and require no API key. The
    // custom Appertivo markers and restrained container styling keep it from
    // reading like a default Google map.
    var osm = window.L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 19,
      attribution: '&copy; OpenStreetMap contributors',
    });
    osm.addTo(map);

    var bounds = [];
    pins.forEach(function (pin) {
      var lat = Number(pin.dataset.lat);
      var lng = Number(pin.dataset.lng);
      if (!Number.isFinite(lat) || !Number.isFinite(lng)) return;
      var isYou = pin.dataset.you === '1';
      var icon = window.L.divIcon({
        className: 'nb-leaflet-pin' + (isYou ? ' you' : ''),
        html: '<span aria-hidden="true"></span>' + (isYou ? '<span class="nb-leaflet-label">You</span>' : ''),
        iconSize: isYou ? [28, 34] : [19, 19],
        iconAnchor: isYou ? [14, 17] : [9, 9],
      });
      var marker = window.L.marker([lat, lng], { icon: icon, title: pin.dataset.name }).addTo(map);
      marker.bindTooltip(pin.dataset.name, { direction: isYou ? 'right' : 'top', offset: isYou ? [10, 0] : [0, -7] });
      bounds.push([lat, lng]);
    });

    if (bounds.length === 1) map.setView(bounds[0], 14);
    else if (bounds.length > 1) map.fitBounds(bounds, { padding: [28, 28], maxZoom: 15 });
    root.classList.add('is-leaflet');
    root.querySelector('.nb-map-fallback').setAttribute('aria-hidden', 'true');
    window.setTimeout(function () { map.invalidateSize(); }, 50);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
