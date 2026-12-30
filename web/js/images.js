/* Wczytywanie i zmniejszanie obrazków przed wysłaniem. */
'use strict';

var MAX_IMAGE_BYTES = 3 * 1024 * 1024;

function dataUrlBytes(u) {
  var i = u.indexOf(',');
  return i < 0 ? 0 : Math.floor((u.length - i - 1) * 3 / 4);
}

function compressImageToDataUrl(file, maxBytes, cb) {
  var URL_ = window.URL || window.webkitURL;
  var src = URL_.createObjectURL(file);
  var img = new Image();
  img.onload = function () {
    try {
      var scale = Math.min(1, 2560 / Math.max(img.width, img.height, 1));
      var type = (file.type === 'image/png' || file.type === 'image/webp' || file.type === 'image/gif') ? 'image/webp' : 'image/jpeg';
      var q = 0.86;
      var out = null;
      var triedFallback = false;
      for (var attempt = 0; attempt < 18; attempt++) {
        var w = Math.max(1, Math.round(img.width * scale));
        var h = Math.max(1, Math.round(img.height * scale));
        var canvas = document.createElement('canvas');
        canvas.width = w;
        canvas.height = h;
        var ctx = canvas.getContext('2d');
        ctx.drawImage(img, 0, 0, w, h);
        out = canvas.toDataURL(type, q);
        if (out.indexOf('data:' + type) !== 0 && type !== 'image/jpeg' && !triedFallback) {
          triedFallback = true;
          type = 'image/jpeg';
          q = 0.85;
          attempt--;
          continue;
        }
        if (dataUrlBytes(out) <= maxBytes) break;
        if (q > 0.55) {
          q -= 0.08;
        } else {
          scale *= 0.8;
          q = 0.8;
        }
      }
      try { URL_.revokeObjectURL(src); } catch (e) {}
      cb(null, out);
    } catch (e) {
      try { URL_.revokeObjectURL(src); } catch (e2) {}
      cb(e);
    }
  };
  img.onerror = function () {
    try { URL_.revokeObjectURL(src); } catch (e) {}
    cb(new Error('Nie udało się zdekodować obrazka.'));
  };
  img.src = src;
}

/* Zwraca Promise z data URL nie większym niż limit serwera; onCompress wywoływane przed konwersją. */
function imageDataUrl(file, onCompress) {
  return readFile(file).then(function (dataUrl) {
    if (dataUrlBytes(dataUrl) <= MAX_IMAGE_BYTES) return dataUrl;
    if (onCompress) onCompress();
    return new Promise(function (resolve, reject) {
      compressImageToDataUrl(file, MAX_IMAGE_BYTES - 64 * 1024, function (err, out) {
        if (err || !out || dataUrlBytes(out) > MAX_IMAGE_BYTES) reject(err || new Error('Nie udało się zmniejszyć obrazka poniżej 3 MB.'));
        else resolve(out);
      });
    });
  });
}
