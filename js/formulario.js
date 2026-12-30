        const fileInput = document.getElementById('foto-input');
        const fileNameDisplay = document.getElementById('nombre-archivo');

        fileInput.addEventListener('change', function() {
            if (this.files && this.files.length > 0) {
                fileNameDisplay.classList.remove('hidden');
            } else {
                fileNameDisplay.classList.add('hidden');
            }
        });

        const nubesSeleccionadas = new Set();

        function crearTarjetasNubes() {
            const cont = document.getElementById('tarjetas-nubes');
            cont.innerHTML = NUBES.map(function(n) {
                return '<button type="button" data-nube="' + n.slug + '" class="nube-chip flex flex-col items-center gap-1 p-3 rounded-2xl border-4 border-sky-100 bg-white hover:border-sky-300 transition text-center">' +
                    '<span class="text-2xl">' + n.emoji + '</span>' +
                    '<span class="text-[11px] font-black text-sky-900 leading-tight">' + n.facil + '</span>' +
                    '<span class="text-[9px] font-bold text-sky-400">' + n.real + '</span>' +
                '</button>';
            }).join('');
            cont.querySelectorAll('.nube-chip').forEach(function(chip) {
                chip.addEventListener('click', function() {
                    const slug = chip.dataset.nube;
                    if (nubesSeleccionadas.has(slug)) nubesSeleccionadas.delete(slug);
                    else nubesSeleccionadas.add(slug);
                    chip.classList.toggle('border-sky-500', nubesSeleccionadas.has(slug));
                    chip.classList.toggle('bg-sky-100', nubesSeleccionadas.has(slug));
                    document.getElementById('input-nubes').value = Array.from(nubesSeleccionadas).join(',');
                });
            });
        }
        crearTarjetasNubes();

        // Rueda de octas: un círculo de 8 porciones. Tocar una porción "llena" el
        // cielo hasta ahí (como un medidor), que es más fácil de usar con el dedo
        // que tildar cada octavo por separado.
        let octasActual = 0;
        function polarACartesiano(cx, cy, r, anguloGrados) {
            const anguloRad = (anguloGrados - 90) * Math.PI / 180;
            return { x: cx + r * Math.cos(anguloRad), y: cy + r * Math.sin(anguloRad) };
        }
        function crearRuedaOctas() {
            const svg = document.getElementById('rueda-octas');
            const cx = 100, cy = 100, r = 90;
            let html = '';
            for (let i = 0; i < 8; i++) {
                const inicio = polarACartesiano(cx, cy, r, i * 45);
                const fin = polarACartesiano(cx, cy, r, (i + 1) * 45);
                const d = 'M' + cx + ',' + cy + ' L' + inicio.x + ',' + inicio.y + ' A' + r + ',' + r + ' 0 0,1 ' + fin.x + ',' + fin.y + ' Z';
                html += '<path d="' + d + '" data-octa="' + (i + 1) + '" fill="#f1f5f9" stroke="#38bdf8" stroke-width="2"></path>';
            }
            svg.innerHTML = html;
            svg.querySelectorAll('path').forEach(function(p) {
                p.addEventListener('click', function() { fijarOctas(+p.dataset.octa); });
            });
        }
        function fijarOctas(n) {
            octasActual = n;
            document.getElementById('octas-numero').textContent = n;
            document.getElementById('input-octas').value = n;
            document.querySelectorAll('#rueda-octas path').forEach(function(p) {
                p.setAttribute('fill', (+p.dataset.octa <= n) ? '#38bdf8' : '#f1f5f9');
            });
        }
        crearRuedaOctas();
        document.getElementById('btn-octas-reset').addEventListener('click', function() { fijarOctas(0); });

        // Sol visible: Sí / A medias / No (un solo botón activo a la vez)
        document.querySelectorAll('.sol-btn').forEach(function(btn) {
            btn.className = 'sol-btn flex-1 py-3 rounded-2xl font-black text-sm border-4 border-sky-100 bg-white text-sky-800 transition';
            btn.addEventListener('click', function() {
                document.getElementById('input-sol').value = btn.dataset.sol;
                document.querySelectorAll('.sol-btn').forEach(function(b) {
                    b.className = 'sol-btn flex-1 py-3 rounded-2xl font-black text-sm border-4 transition ' +
                        (b === btn ? 'border-sky-500 bg-sky-500 text-white' : 'border-sky-100 bg-white text-sky-800');
                });
            });
        });

        // Mostrar la sección de cielo solo cuando eligen ese tipo de reporte, y
        // cambiar el texto de la foto para pedir que no salgan personas.
        const labelFoto = document.getElementById('label-foto');
        document.querySelector('select[name="Tipo_Reporte"]').addEventListener('change', function(e) {
            const esCielo = e.target.value === 'cielo';
            document.getElementById('seccion-cielo').classList.toggle('hidden', !esCielo);
            labelFoto.textContent = esCielo
                ? '📸 ¡Sacá una foto del cielo (sin que salgan personas)! (Opcional)'
                : '📸 ¡Subí una foto del cielo o el pluviómetro! (Opcional)';
        });

        // Si venimos desde cielo-ar.html?octas=N (el contador de octas de la
        // herramienta de realidad aumentada), precargar el formulario: tipo
        // "cielo", esas octas ya marcadas, y bajar directo al formulario.
        (function leerOctasDeQueryParam() {
            const octas = new URLSearchParams(location.search).get('octas');
            if (octas == null) return;
            const n = Math.max(0, Math.min(8, parseInt(octas, 10) || 0));
            const select = document.querySelector('select[name="Tipo_Reporte"]');
            select.value = 'cielo';
            select.dispatchEvent(new Event('change'));
            fijarOctas(n);
        })();

        // Capa base de todos los mapas de Leaflet de esta página: Argenmap del
        // IGN (tiene que decir "Malvinas", nunca "Falkland").
        const mapaFormulario = L.map('mapa-formulario').setView([-34.95, -57.7], 9);
        capaArgenmap().addTo(mapaFormulario);
        let marcadorFormulario = null;

        function marcarUbicacionFormulario(lat, lon, centrar) {
            document.getElementById('input-latitud').value = lat;
            document.getElementById('input-longitud').value = lon;
            if (marcadorFormulario) mapaFormulario.removeLayer(marcadorFormulario);
            marcadorFormulario = L.marker([lat, lon]).addTo(mapaFormulario);
            if (centrar) mapaFormulario.setView([lat, lon], 14);
        }

        // Tocar el ícono de una escuela marca directamente su ubicación en el reporte.
        agregarEscuelasAlMapa(mapaFormulario, function(esc) {
            marcarUbicacionFormulario(esc.c[0], esc.c[1], true);
            ubicacionStatus.textContent = '¡Ubicación de ' + esc.n + ' marcada! ✅';
            ubicacionStatus.classList.remove('hidden');
        });

        mapaFormulario.on('click', function(e) {
            marcarUbicacionFormulario(e.latlng.lat, e.latlng.lng, false);
            ubicacionStatus.textContent = '¡Ubicación marcada en el mapa! ✅';
            ubicacionStatus.classList.remove('hidden');
        });

        // Botón "Usar mi ubicación actual": guarda lat/lon y centra el mapa ahí.
        const btnUbicacion = document.getElementById('btn-ubicacion');
        const ubicacionStatus = document.getElementById('ubicacion-status');
        btnUbicacion.addEventListener('click', function() {
            if (!navigator.geolocation) {
                ubicacionStatus.textContent = 'Tu navegador no permite compartir ubicación.';
                ubicacionStatus.classList.remove('hidden');
                return;
            }
            ubicacionStatus.textContent = 'Buscando tu ubicación...';
            ubicacionStatus.classList.remove('hidden');
            navigator.geolocation.getCurrentPosition(function(pos) {
                marcarUbicacionFormulario(pos.coords.latitude, pos.coords.longitude, true);
                ubicacionStatus.textContent = '¡Ubicación agregada al reporte! ✅';
            }, function() {
                ubicacionStatus.textContent = 'No pudimos obtener tu ubicación, marcá el lugar en el mapa o mandá el reporte igual.';
            });
        });

        // Achica la foto en el navegador (lado mayor 1600px, igual que el
        // servidor) antes de mandarla en base64: así las fotos de celular (que
        // suelen pesar varios MB) no tardan tanto en subir ni arriesgan pasarse
        // del tamaño máximo del pedido. El servidor la vuelve a procesar igual
        // (y le borra el EXIF), esto es solo para que el envío sea liviano.
        function redimensionarFoto(file) {
            return new Promise(function(resolve, reject) {
                const img = new Image();
                img.onload = function() {
                    let w = img.width, h = img.height;
                    if (w > FOTO_LADO_MAX || h > FOTO_LADO_MAX) {
                        if (w >= h) { h = Math.round(h * FOTO_LADO_MAX / w); w = FOTO_LADO_MAX; }
                        else { w = Math.round(w * FOTO_LADO_MAX / h); h = FOTO_LADO_MAX; }
                    }
                    const canvas = document.createElement('canvas');
                    canvas.width = w;
                    canvas.height = h;
                    canvas.getContext('2d').drawImage(img, 0, 0, w, h);
                    resolve(canvas.toDataURL('image/jpeg', 0.85));
                    URL.revokeObjectURL(img.src);
                };
                img.onerror = reject;
                img.src = URL.createObjectURL(file);
            });
        }

        // Arma el objeto "extras" del reporte de cielo a partir de los 4 casilleros.
        function extrasElegidos() {
            const mapa = { 'extra-lluvia': 'lluvia', 'extra-truenos': 'truenos', 'extra-niebla': 'niebla', 'extra-viento': 'viento' };
            return Object.keys(mapa).filter(function(id) { return document.getElementById(id).checked; }).map(function(id) { return mapa[id]; });
        }

        document.getElementById('reporteForm').addEventListener('submit', async function(e) {
            e.preventDefault();
            const status = document.getElementById('envio-status');
            const boton = document.getElementById('btn-enviar-reporte');
            const form = e.target;

            const valorEscuela = form.Escuela_Zona.value;
            const idEscuela = valorEscuela === 'Otro Lugar' ? 'otro' : planillaAId[valorEscuela];
            if (!idEscuela) {
                status.className = 'text-sm font-bold mt-3 text-red-500';
                status.textContent = 'No se pudo identificar la escuela (recargá la página e intentá de nuevo).';
                status.classList.remove('hidden');
                return;
            }

            boton.disabled = true;
            status.className = 'text-sm font-bold mt-3 text-slate-400';
            status.textContent = 'Enviando tu reporte...';
            status.classList.remove('hidden');

            const payload = {
                tipo: form.Tipo_Reporte.value,
                escuela: idEscuela,
                reportero: form.Nombre_Apellido.value || undefined,
                resumen: form.Notas_Adicionales.value || undefined,
                sitio_web: form.sitio_web.value, // campo trampa: tiene que llegar vacío
            };
            if (idEscuela === 'otro') {
                payload.lat = form.Latitud.value;
                payload.lon = form.Longitud.value;
            }
            if (payload.tipo === 'lluvia') {
                payload.lluvia_mm = form.Lluvia_mm.value;
                payload.instrumento = form.Instrumento.value;
                payload.periodo = form.Periodo.value;
            }
            if (payload.tipo === 'cielo') {
                payload.cielo = {
                    nubes: Array.from(nubesSeleccionadas),
                    octas: octasActual,
                    sol: form.Sol_Visible.value || null,
                    extras: extrasElegidos(),
                };
            }

            const fotoInputEl = document.getElementById('foto-input');
            if (fotoInputEl.files[0]) {
                payload.foto = await redimensionarFoto(fotoInputEl.files[0]);
            }

            try {
                const res = await fetch(SERVIDOR_URL + '/api/comunidad/reporte', {
                    method: 'POST',
                    mode: 'cors',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload),
                });
                const data = await res.json().catch(function() { return {}; });
                if (!res.ok) throw new Error(data.detail || 'No se pudo enviar el reporte.');

                status.className = 'text-sm font-bold mt-3 text-emerald-600';
                status.textContent = '¡Gracias! Tu reporte quedó pendiente de confirmación. 🌦️';
                form.reset();
                document.getElementById('nombre-archivo').classList.add('hidden');
                // form.reset() limpia los <input> pero no el estado propio de las
                // tarjetas de nubes/rueda de octas/botón de sol, hay que limpiarlo a mano.
                nubesSeleccionadas.clear();
                document.querySelectorAll('.nube-chip').forEach(function(chip) {
                    chip.classList.remove('border-sky-500', 'bg-sky-100');
                });
                fijarOctas(0);
                document.querySelectorAll('.sol-btn').forEach(function(b) {
                    b.className = 'sol-btn flex-1 py-3 rounded-2xl font-black text-sm border-4 border-sky-100 bg-white text-sky-800 transition';
                });
                document.getElementById('seccion-cielo').classList.add('hidden');
                labelFoto.textContent = '📸 ¡Subí una foto del cielo o el pluviómetro! (Opcional)';
            } catch (err) {
                status.className = 'text-sm font-bold mt-3 text-red-500';
                status.textContent = err.message || 'No se pudo enviar. Probá de nuevo en un rato.';
            } finally {
                boton.disabled = false;
            }
        });

