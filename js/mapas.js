        function formatearInicioDeHoyEmas() {
            const hoy = new Date();
            const pad = (n) => n.toString().padStart(2, '0');
            return `${hoy.getFullYear()}-${pad(hoy.getMonth() + 1)}-${pad(hoy.getDate())}%2000:00:00`;
        }

        async function fetchLluviaHoyThingSpeak(estacion) {
            const canales = estacion.channels || [{ id: estacion.id, key: estacion.key }];
            const rainField = estacion.isEmaVerde ? 'field4' : 'field5';
            const inicioHoy = formatearInicioDeHoyEmas();
            const respuestas = await Promise.all(canales.map(function(ch) {
                const apiKeyParam = ch.key ? `&api_key=${ch.key}` : '';
                // timezone: si no, ThingSpeak toma "start" en UTC (= desde las 21 hs de ayer).
                return fetch(`https://api.thingspeak.com/channels/${ch.id}/feeds.json?results=8000${apiKeyParam}&start=${inicioHoy}&timezone=America%2FArgentina%2FBuenos_Aires`).then(function(r) { return r.json(); });
            }));
            let total = 0;
            const timestampsVistos = new Set();
            respuestas.forEach(function(d) {
                (d.feeds || []).forEach(function(f) {
                    let v = parseFloat(f[rainField]);
                    if (isNaN(v) || v < 0) return;
                    // field4 (EMA Verde) solo se resetea cuando el envío a ThingSpeak es
                    // exitoso: tras un corte largo, el primer envío manda de golpe todo lo
                    // acumulado (no la lluvia de un solo intervalo), así que se descarta.
                    if (rainField === 'field4' && v > 10) return;
                    if (estacion.cortarLluviaDesde && new Date(f.created_at) < new Date(estacion.cortarLluviaDesde)) return;
                    if (estacion.rainMult) {
                        // Pluviómetro de cazoleta (EMA Violeta): cada lectura > 0 es UN
                        // volcado de la cazoleta (0.68mm fijos), no una magnitud a escalar.
                        // Al combinar el canal actual con el histórico puede haber
                        // timestamps duplicados: los ignoramos para no contar el mismo
                        // volcado dos veces.
                        if (v === 0 || timestampsVistos.has(f.created_at)) return;
                        timestampsVistos.add(f.created_at);
                        v = estacion.rainMult;
                    }
                    total += v;
                });
            });
            return +total.toFixed(2);
        }

        async function fetchLluviaHoyWU(estacion) {
            const url = `https://api.weather.com/v2/pws/observations/current?stationId=${estacion.wuId}&format=json&units=e&apiKey=${estacion.wuKey}`;
            try {
                const res = await fetch(url, { cache: 'no-store' });
                if (!res.ok) throw new Error('HTTP ' + res.status);
                const data = await res.json();
                const obs = data.observations && data.observations[0];
                const precip = obs && obs.imperial && obs.imperial.precipTotal;
                return precip != null ? +(precip * 25.4).toFixed(2) : null;
            } catch (e) {
                console.error('Error consultando lluvia de', estacion.n, e);
                return null;
            }
        }

        // El archivo de la estación Davis del Observatorio (downld08.txt) es un log de
        // solo HOY: cada fila trae la lluvia del intervalo (mm), así que sumar todas
        // las filas da directamente el acumulado del día, sin necesidad de filtrar por
        // fecha como con ThingSpeak/Wunderground.
        async function fetchLluviaHoyDavis(estacion) {
            try {
                const res = await fetch(estacion.davisUrl, { cache: 'no-store' });
                const texto = await res.text();
                const lineas = texto.split('\n').map(function(l) { return l.trim(); }).filter(function(l) { return l.length; });
                let total = 0;
                lineas.forEach(function(linea) {
                    if (/^-+$/.test(linea)) return;
                    const cols = linea.split(/\s+/);
                    if (cols.length < 28 || !/^\d{2}\/\d{2}\/\d{2}$/.test(cols[0])) return;
                    const r = parseFloat(cols[16]);
                    if (!isNaN(r) && r >= 0) total += r;
                });
                return +total.toFixed(2);
            } catch (e) {
                console.error('Error consultando lluvia de', estacion.n, e);
                return null;
            }
        }

        async function agregarEmasAlMapaLluvia(mapa) {
            if (!mapa) return;
            const iconoEma = L.divIcon({
                html: '<div style="background:#1e3a8a;border:2px solid #ffffff;border-radius:9999px;width:24px;height:24px;display:flex;align-items:center;justify-content:center;font-size:13px;box-shadow:0 2px 4px rgba(0,0,0,0.3);">📡</div>',
                className: '',
                iconSize: [24, 24],
                iconAnchor: [12, 12]
            });

            await Promise.all(ESTACIONES_EMA.filter(function(e) { return e.live; }).map(async function(estacion) {
                try {
                    const mm = estacion.source === 'davis' ? await fetchLluviaHoyDavis(estacion)
                        : estacion.source === 'wunderground' ? await fetchLluviaHoyWU(estacion)
                        : await fetchLluviaHoyThingSpeak(estacion);
                    if (mm == null || isNaN(mm) || mm <= 0) return;
                    const marcador = L.marker(estacion.c, { icon: iconoEma, zIndexOffset: 500 }).addTo(mapa);
                    marcador.bindPopup('<b>' + estacion.n + '</b><br>Estación meteorológica (EMA)<br>' + mm.toFixed(1) + ' mm hoy');
                    marcador.bindTooltip(mm.toFixed(1) + ' mm', {
                        permanent: true,
                        direction: 'top',
                        offset: [0, -6],
                        className: 'tooltip-lluvia'
                    });
                } catch (e) {
                    console.error('No se pudo cargar la lluvia de', estacion.n, e);
                }
            }));
        }

        let mapasReportesInstancias = [];
        let mapaLluviaInstancia = null;
        let mapaFenomenosInstancia = null;

        // El mapa de Comunidad muestra un mapa por vez (precipitación u otros
        // reportes), con dos botones para elegir. Ambos mapas de Leaflet ya están
        // creados de entrada (pintarMapa los arma igual), acá solo se cambia cuál
        // contenedor está visible.
        function mostrarMapaComunidad(tipo) {
            const esPP = tipo === 'pp';
            document.getElementById('mapa-reportes-lluvia').classList.toggle('hidden', !esPP);
            document.getElementById('mapa-reportes-fenomenos').classList.toggle('hidden', esPP);

            const activo = 'bg-sky-600 text-white border-sky-600';
            const inactivo = 'bg-white text-slate-500 border-slate-200 hover:border-sky-300';
            document.getElementById('btn-mapa-pp').className = `px-5 py-2.5 rounded-xl font-black text-sm border-2 transition ${esPP ? activo : inactivo}`;
            document.getElementById('btn-mapa-otros').className = `px-5 py-2.5 rounded-xl font-black text-sm border-2 transition ${!esPP ? activo : inactivo}`;

            document.getElementById('titulo-mapa-comunidad').textContent = esPP ? '¿Dónde está lloviendo?' : '¿Qué más están reportando?';
            document.getElementById('descripcion-mapa-comunidad').innerHTML = esPP
                ? 'Mirá los reportes de lluvia de la comunidad (🌧️) y el acumulado de hoy de las estaciones meteorológicas (📡).'
                : 'Rocío, heladas, granizo, niebla y otras observaciones de la comunidad.';

            // Un mapa de Leaflet que estuvo oculto (display:none) no calcula bien su
            // tamaño hasta que se le avisa que ahora sí es visible.
            const mapaVisible = esPP ? mapaLluviaInstancia : mapaFenomenosInstancia;
            if (mapaVisible) setTimeout(function() { mapaVisible.invalidateSize(); }, 50);
        }
        document.getElementById('btn-mapa-pp').addEventListener('click', function() { mostrarMapaComunidad('pp'); });
        document.getElementById('btn-mapa-otros').addEventListener('click', function() { mostrarMapaComunidad('otros'); });

        function pintarMapa(reportes, contenedorId, mostrarValorLluvia) {
            const mapa = L.map(contenedorId).setView([-34.95, -57.7], 9);
            mapasReportesInstancias.push(mapa);
            capaArgenmap().addTo(mapa);

            agregarEscuelasAlMapa(mapa);

            const puntos = ESCUELAS.map(function(esc) { return esc.c; });
            reportes.forEach(function(r) {
                if (r.lat == null || r.lon == null) return;
                const tipo = TIPO_INFO[r.tipo] || TIPO_INFO.otro;
                const hayLluvia = r.lluvia_mm !== undefined && r.lluvia_mm !== null;
                const marcador = L.circleMarker([r.lat, r.lon], {
                    radius: 10,
                    color: '#fff',
                    weight: 2,
                    fillColor: tipo.dot,
                    fillOpacity: 0.9
                }).addTo(mapa);

                // Globito con el valor de lluvia siempre visible al lado del punto
                if (mostrarValorLluvia && hayLluvia) {
                    marcador.bindTooltip(r.lluvia_mm + ' mm', {
                        permanent: true,
                        direction: 'top',
                        offset: [0, -8],
                        className: 'tooltip-lluvia'
                    });
                }

                const fotoPopup = r.foto_url
                    ? '<img src="' + urlFoto(r) + '" alt="" draggable="false" class="reporte-foto" style="width:160px;height:110px;object-fit:cover;border-radius:10px;margin-bottom:6px;display:block;cursor:zoom-in;">'
                    : '';
                marcador.bindPopup(
                    fotoPopup +
                    '<strong>' + escaparHtml(r.escuela_nombre || tipo.label) + '</strong><br>' +
                    tipo.label + '<br>' +
                    (hayLluvia ? '🌧️ ' + r.lluvia_mm + ' mm<br>' : '') +
                    '<span style="color:#64748b">' + formatearFecha(r.ts) + '</span>' +
                    (r.tipo === 'cielo' ? htmlSeccionSatelite(r) : '')
                );
                puntos.push([r.lat, r.lon]);
            });

            if (puntos.length) {
                mapa.fitBounds(puntos, { padding: [30, 30], maxZoom: 13 });
            }

            return mapa;
        }

        // Trae los reportes aprobados directo del servidor (reemplaza la lectura
        // de la Google Sheet por gviz: el servidor ya es la fuente de verdad).
        // dias=30 para tener de sobra tanto los de "hoy" como los "anteriores".
        let mapaCieloInstancia = null;
        function pintarMapaCielo(reportes) {
            const mapa = L.map('mapa-cielo').setView([-35.1, -57.7], 9);
            mapaCieloInstancia = mapa;
            capaArgenmap().addTo(mapa);

            agregarEscuelasAlMapa(mapa);

            const iconoCielo = L.divIcon({
                html: '<div style="background:#ffffff;border:2px solid #4f46e5;border-radius:9999px;width:30px;height:30px;display:flex;align-items:center;justify-content:center;font-size:16px;box-shadow:0 2px 4px rgba(0,0,0,0.3);">☁️</div>',
                className: '',
                iconSize: [30, 30],
                iconAnchor: [15, 15]
            });

            const puntos = ESCUELAS.map(function(esc) { return esc.c; });
            reportes.forEach(function(r) {
                if (r.lat == null || r.lon == null) return;
                const nombresNubes = r.cielo.nubes.map(function(slug) {
                    const n = NUBES.find(function(x) { return x.slug === slug; });
                    return n ? n.emoji + ' ' + n.facil : slug;
                }).join(', ') || 'Sin nubes elegidas';
                const solTexto = { si: '☀️ Sí se ve el sol', parcial: '⛅ Se ve a medias', no: '🚫 No se ve' }[r.cielo.sol] || '';
                const marcador = L.marker([r.lat, r.lon], { icon: iconoCielo }).addTo(mapa);
                marcador.bindPopup(
                    dibujarCieloSVG(r) +
                    '<strong>' + escaparHtml(r.escuela_nombre || 'Reporte de cielo') + '</strong><br>' +
                    nombresNubes + '<br>' +
                    r.cielo.octas + '/8 octavos tapados<br>' +
                    solTexto + '<br>' +
                    '<span style="color:#64748b">' + formatearFecha(r.ts) + '</span>'
                );
                puntos.push([r.lat, r.lon]);
            });
            if (puntos.length) mapa.fitBounds(puntos, { padding: [40, 40], maxZoom: 11 });
            return mapa;
        }

        // ── MAPA 3D DE REPORTES ("placa animada") ────────────────────────────
        // Agrupa los reportes aprobados de los últimos 7 días por escuela (o por
        // lat/lon redondeados para "otro lugar"), y arma con eso: una columna
        // 3D por escuela (alto = cantidad de reportes, color = último cielo),
        // una nube/sol flotando arriba, y un título armado con los datos.
        function hayWebGL() {
            try {
                const c = document.createElement('canvas');
                return !!(c.getContext('webgl2') || c.getContext('webgl'));
            } catch (e) {
                return false;
            }
        }
        function agruparReportesPorEscuela(reportes) {
            const grupos = new Map(); // clave -> { lat, lon, nombre, reportes: [] }
            reportes.forEach(function(r) {
                if (r.lat == null || r.lon == null) return;
                const clave = r.escuela || (r.lat.toFixed(1) + ',' + r.lon.toFixed(1));
                if (!grupos.has(clave)) {
                    grupos.set(clave, { lat: r.lat, lon: r.lon, nombre: r.escuela_nombre || 'Otros lugares', reportes: [] });
                }
                grupos.get(clave).reportes.push(r);
            });
            return Array.from(grupos.values()).map(function(g) {
                g.reportes.sort(function(a, b) { return new Date(b.ts) - new Date(a.ts); });
                // El más reciente manda la posición exacta (por si "otro lugar"
                // varía un poco de un reporte a otro dentro del mismo casillero).
                g.lat = g.reportes[0].lat;
                g.lon = g.reportes[0].lon;
                g.total = g.reportes.length;
                g.ultimoCielo = g.reportes.find(function(r) { return r.tipo === 'cielo' && r.cielo; }) || null;
                g.hayLluviaReciente = g.reportes.some(function(r) { return r.tipo === 'lluvia'; });
                return g;
            });
        }

        function colorDeGrupo(g) {
            if (g.ultimoCielo && g.ultimoCielo.cielo.extras.indexOf('truenos') !== -1) return COLOR_TRUENOS;
            if (g.hayLluviaReciente || (g.ultimoCielo && g.ultimoCielo.cielo.extras.indexOf('lluvia') !== -1)) return COLOR_LLUVIA_3D;
            if (g.ultimoCielo) {
                const octas = g.ultimoCielo.cielo.octas;
                if (octas <= 2) return COLOR_DESPEJADO;
                if (octas <= 5) return COLOR_PARCIAL;
                return COLOR_CUBIERTO;
            }
            return COLOR_SIN_DATO;
        }

        // Arma el contenido de una nube/sol a mano (con textContent), no con
        // innerHTML: el nombre de la escuela puede venir de texto libre
        // ("otro lugar") y no queremos que se interprete como HTML. Separa
        // "encabezado" (escuela + hora, siempre visible) de "cuerpo" (el
        // resto, que sí puede desplazarse) para que el popup de escritorio y
        // la hoja de celular puedan armar cada uno su propio contenedor con
        // scroll sin perder nunca el nombre de la escuela de vista.
        function construirContenidoCielo(g, mapa) {
            const r = g.ultimoCielo;

            const encabezado = document.createElement('div');
            const titulo = document.createElement('strong');
            titulo.textContent = g.nombre;
            titulo.style.cssText = 'display:block;';
            encabezado.appendChild(titulo);
            const pHora = document.createElement('div');
            pHora.style.cssText = 'color:#64748b;font-size:11px;';
            // Siempre en formato 24hs ("18:40 hs", nunca "p. m.").
            pHora.textContent = horaArgentina(r.ts) + ' hs';
            encabezado.appendChild(pHora);

            const cuerpo = document.createElement('div');

            // b) Octas y sol en una fila de 2 columnas; la nube va en su
            // propia fila, de ancho completo, para que el nombre nunca se
            // corte ("Nimbostrato" entero, con lugar para pasar a 2 líneas).
            function columnaDato(valorGrande, etiquetaChica) {
                const col = document.createElement('div');
                col.style.cssText = 'flex:1;text-align:center;min-width:0;';
                const grande = document.createElement('div');
                grande.style.cssText = 'font-size:18px;font-weight:900;color:#0f172a;';
                grande.textContent = valorGrande;
                const chica = document.createElement('div');
                chica.style.cssText = 'font-size:9px;font-weight:700;color:#94a3b8;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;';
                chica.textContent = etiquetaChica;
                col.appendChild(grande);
                col.appendChild(chica);
                return col;
            }
            const filaOctasSol = document.createElement('div');
            filaOctasSol.style.cssText = 'display:flex;gap:8px;margin-top:8px;';
            filaOctasSol.appendChild(columnaDato(r.cielo.octas + '/8', 'octas'));
            const SOL_EMOJI = { si: '☀️', parcial: '🌤️', no: '☁️' };
            filaOctasSol.appendChild(columnaDato(SOL_EMOJI[r.cielo.sol] || '❔', 'sol'));
            cuerpo.appendChild(filaOctasSol);

            const nube = NUBES.find(function(n) { return r.cielo.nubes.indexOf(n.slug) !== -1; });
            const cieloDespejado = !nube && r.cielo.octas === 0;
            const filaNube = document.createElement('div');
            filaNube.style.cssText = 'text-align:center;margin-top:6px;margin-bottom:8px;';
            const nubeGrande = document.createElement('div');
            nubeGrande.style.cssText = 'font-size:14px;font-weight:900;color:#0f172a;line-height:1.3;';
            nubeGrande.textContent = nube ? nube.real : (cieloDespejado ? '☀️ Cielo despejado' : '—');
            const nubeChica = document.createElement('div');
            nubeChica.style.cssText = 'font-size:9px;font-weight:700;color:#94a3b8;';
            nubeChica.textContent = nube ? nube.facil : '';
            filaNube.appendChild(nubeGrande);
            filaNube.appendChild(nubeChica);
            cuerpo.appendChild(filaNube);

            // c) La foto (si hay, toca para agrandar) o si no el dibujo, 120px de alto como máximo.
            if (r.foto_url) {
                const img = document.createElement('img');
                img.src = SERVIDOR_URL + r.foto_url;
                img.alt = '';
                img.draggable = false;
                img.className = 'reporte-foto';
                img.style.cssText = 'width:100%;height:120px;object-fit:cover;border-radius:10px;display:block;cursor:zoom-in;margin-bottom:8px;';
                cuerpo.appendChild(img);
            } else {
                const dibujo = document.createElement('div');
                dibujo.style.cssText = 'max-height:120px;overflow:hidden;margin-bottom:8px;';
                dibujo.innerHTML = dibujarCieloSVG(r); // SVG armado por nosotros, no por el usuario
                cuerpo.appendChild(dibujo);
            }

            // d) Comparación con el satélite (si el servidor la mandó).
            const seccionSatelite = domSeccionSatelite(r);
            if (seccionSatelite) cuerpo.appendChild(seccionSatelite);

            if (r.resumen) {
                const pResumen = document.createElement('div');
                pResumen.style.cssText = 'font-size:12px;color:#475569;margin-top:8px;';
                pResumen.textContent = r.resumen;
                cuerpo.appendChild(pResumen);
            }

            const idEscuela = g.reportes[0].escuela;
            const nombreEma = EMA_POR_PLANILLA[idAPlanilla[idEscuela]];
            if (nombreEma) {
                const linkEma = document.createElement('a');
                linkEma.href = 'red-meteorologica.html?estacion=' + encodeURIComponent(nombreEma);
                linkEma.textContent = '📡 Ver estación en vivo';
                linkEma.style.cssText = 'display:block;margin-top:8px;font-size:12px;font-weight:700;color:#0ea5e9;text-decoration:underline;';
                cuerpo.appendChild(linkEma);
            }

            const btnMas = document.createElement('button');
            btnMas.type = 'button';
            btnMas.textContent = g.total > 1 ? ('Ver detalle (+' + (g.total - 1) + ' más de este lugar)') : 'Ver detalle';
            btnMas.style.cssText = 'margin-top:8px;font-size:12px;font-weight:700;color:#2563eb;background:none;border:none;padding:0;cursor:pointer;text-decoration:underline;';
            btnMas.addEventListener('click', function(e) {
                e.stopPropagation();
                abrirDetalleReporte(r);
            });
            cuerpo.appendChild(btnMas);

            return { encabezado: encabezado, cuerpo: cuerpo };
        }

        // Popup de escritorio: encabezado fijo arriba (nunca se desplaza,
        // así el nombre de la escuela siempre se ve) y solo el cuerpo con
        // scroll propio, arrancando siempre desde arriba.
        function construirPopupCielo(g, mapa, alturaMaxima) {
            const partes = construirContenidoCielo(g, mapa);
            const cont = document.createElement('div');
            cont.style.cssText = 'max-height:' + Math.round(alturaMaxima) + 'px;width:230px;display:flex;flex-direction:column;overflow:hidden;';
            partes.encabezado.className = 'encabezado-popup-cielo';
            partes.encabezado.style.cssText += 'flex:0 0 auto;padding-bottom:8px;border-bottom:1px solid #e2e8f0;margin-bottom:8px;';
            partes.cuerpo.className = 'cuerpo-popup-cielo';
            // overflow-anchor:none evita que el navegador reacomode el
            // scroll solo cuando la foto termina de cargar y cambia la
            // altura del contenido.
            partes.cuerpo.style.cssText += 'flex:1 1 auto;overflow-y:auto;overflow-anchor:none;min-height:0;';
            cont.appendChild(partes.encabezado);
            cont.appendChild(partes.cuerpo);
            return cont;
        }

        // Celular (< 640px): en vez del popup de MapLibre (que en pantallas
        // chicas quedaba recortado), el detalle se muestra como una hoja que
        // sube desde abajo. Mientras está abierta se ocultan del todo la
        // tarjeta de título, el selector de día y "Vista simple" (no solo
        // se los tapa con z-index): así la ✕ de la hoja no se mezcla con la
        // ⓘ ni con ningún otro botón de arriba.
        const IDS_OCULTAR_CON_HOJA = ['tarjeta-titulo-mapa3d', 'selector-dia-mapa3d', 'btn-vista-3d'];
        function abrirHojaCielo(g, mapa) {
            const hoja = document.getElementById('hoja-popup-cielo');
            const cuerpoHoja = document.getElementById('hoja-popup-cielo-cuerpo');
            const partes = construirContenidoCielo(g, mapa);
            cuerpoHoja.innerHTML = '';
            cuerpoHoja.appendChild(partes.encabezado);
            cuerpoHoja.appendChild(partes.cuerpo);
            cuerpoHoja.scrollTop = 0;
            hoja.classList.remove('hidden');
            IDS_OCULTAR_CON_HOJA.forEach(function(id) {
                const el = document.getElementById(id);
                if (!el) return;
                el.dataset.ocultoPorHoja = el.classList.contains('hidden') ? '0' : '1';
                el.classList.add('hidden');
            });
        }
        function cerrarHojaCielo() {
            document.getElementById('hoja-popup-cielo').classList.add('hidden');
            IDS_OCULTAR_CON_HOJA.forEach(function(id) {
                const el = document.getElementById(id);
                if (el && el.dataset.ocultoPorHoja === '1') el.classList.remove('hidden');
            });
        }
        document.getElementById('btn-cerrar-hoja-cielo').addEventListener('click', cerrarHojaCielo);

        // Ícono según las octas (0-1 ☀️, 2-5 ⛅, 6-7 🌥️, 8 ☁️), o 🌫️ si el
        // reporte marcó niebla entre los extras.
        function iconoPorOctas(g) {
            if (!g.ultimoCielo) return '❔';
            if (g.ultimoCielo.cielo.extras && g.ultimoCielo.cielo.extras.indexOf('niebla') !== -1) return '🌫️';
            const octas = g.ultimoCielo.cielo.octas;
            if (octas <= 1) return '☀️';
            if (octas <= 5) return '⛅';
            if (octas <= 7) return '🌥️';
            return '☁️';
        }
        // Anillo de progreso (como el símbolo de nubosidad de las cartas
        // sinópticas): se llena en octavos según cuánto cielo está tapado.
        function estiloAnilloOctas(g) {
            const octas = g.ultimoCielo ? g.ultimoCielo.cielo.octas : 0;
            const grados = Math.round((octas / 8) * 360);
            return 'background: conic-gradient(' + colorDeGrupo(g) + ' ' + grados + 'deg, rgba(255,255,255,.45) ' + grados + 'deg 360deg);';
        }
        // Marcador circular de 36px (ícono + anillo de octas), con el nombre
        // corto de la escuela abajo y un numerito si hay más de un reporte.
        function domMarcadorCielo(g) {
            const el = document.createElement('div');
            el.className = 'marcador-cielo-3d';
            // Sin "position" acá: este div es el que se le pasa a
            // maplibregl.Marker, que depende de que SU "position:absolute"
            // (puesto por la librería vía la clase .maplibregl-marker) no
            // esté pisado. Un "position:relative" acá lo saca del
            // posicionamiento absoluto y lo deja en el flujo normal del
            // documento, corrido por los marcadores anteriores (así
            // aparecían escuelas a decenas de km de su lugar real). Lo que
            // necesite posicionarse relativo a este marcador (la insignia
            // "+N") lo hace respecto del anillo, no de este elemento.
            el.style.cssText = 'display:flex;flex-direction:column;align-items:center;cursor:pointer;';

            const anillo = document.createElement('div');
            anillo.style.cssText = 'position:relative;width:36px;height:36px;border-radius:50%;padding:3px;box-shadow:0 2px 6px rgba(0,0,0,.35);' + estiloAnilloOctas(g);
            const circulo = document.createElement('div');
            circulo.style.cssText = 'width:100%;height:100%;border-radius:50%;background:#fff;display:flex;align-items:center;justify-content:center;font-size:17px;line-height:1;';
            circulo.textContent = iconoPorOctas(g);
            anillo.appendChild(circulo);

            if (g.total > 1) {
                // Globito pegado al borde del anillo (no del marcador entero:
                // el marcador es más ancho por el nombre de abajo, y eso
                // dejaba el "+N" flotando lejos del círculo).
                const insignia = document.createElement('span');
                insignia.textContent = '+' + (g.total - 1);
                insignia.title = g.total + ' reportes de este lugar';
                insignia.style.cssText = 'position:absolute;top:-4px;right:-4px;background:#1e293b;color:#fff;font-size:9px;font-weight:900;padding:1px 4px;border-radius:999px;border:2px solid #fff;line-height:1.3;';
                anillo.appendChild(insignia);
            }
            el.appendChild(anillo);

            const nombre = document.createElement('span');
            nombre.className = 'nombre-marcador-cielo';
            nombre.textContent = nombreCortoEscuela(g.reportes[0].escuela, g.nombre);
            nombre.style.cssText = 'margin-top:3px;font-size:10px;font-weight:900;color:#fff;background:rgba(15,23,42,.72);' +
                'padding:1px 6px;border-radius:999px;max-width:92px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;';
            el.appendChild(nombre);

            return el;
        }

        // Marcador de "racimo": varios reportes que quedarían a menos de
        // ~40px en pantalla se agrupan en un solo círculo numerado; al
        // tocarlo, el mapa se acerca lo suficiente para separarlos.
        function domMarcadorRacimoCielo(gruposDelRacimo, totalReportes) {
            const el = document.createElement('div');
            el.className = 'marcador-cielo-3d';
            const circulo = document.createElement('div');
            circulo.style.cssText = 'width:38px;height:38px;border-radius:50%;background:#1e293b;color:#fff;' +
                'display:flex;align-items:center;justify-content:center;font-size:14px;font-weight:900;' +
                'box-shadow:0 2px 6px rgba(0,0,0,.35);border:3px solid #fff;';
            circulo.textContent = String(gruposDelRacimo.length);
            circulo.title = gruposDelRacimo.map(function(g) { return g.nombre; }).join(', ') +
                ' (' + totalReportes + ' reporte' + (totalReportes === 1 ? '' : 's') + ') · tocá para acercar';
            el.appendChild(circulo);
            return el;
        }

        let marcadoresNubes3D = [];
        let ultimosGruposConCielo = [];
        // Agrupa en "racimos" los marcadores que quedarían a menos de 40px
        // en pantalla (la distancia real en píxeles depende del zoom
        // actual, por eso se recalcula en cada 'moveend'). Un racimo de 1
        // sola escuela se dibuja como siempre; uno de varias, como un
        // círculo numerado que acerca el zoom al tocarlo.
        function agregarMarcadoresNubes(mapa, grupos) {
            marcadoresNubes3D.forEach(function(m) { m.remove(); });
            marcadoresNubes3D = [];
            if (!grupos.length) return;

            const puntos = grupos.map(function(g) {
                const p = mapa.project([g.lon, g.lat]);
                return { g: g, x: p.x, y: p.y };
            });
            // Se mide con la caja del marcador (ancho x alto en pantalla),
            // no con la distancia entre los puntos centrales: dos marcadores
            // alineados en diagonal pueden tener el centro lejos y igual
            // pisarse, o estar "cerca" en línea recta y no tocarse en
            // ningún eje.
            // El marcador con su nombre ocupa ~64px de alto (36 del
            // círculo + el nombre debajo), no solo los 36 del círculo: con
            // una caja más baja, el nombre de uno llegaba a tapar el
            // círculo del de al lado sin que se consideraran "pisados".
            const ANCHO_RACIMO = 44, ALTO_RACIMO = 64;
            const racimos = [];
            const visitado = new Array(puntos.length).fill(false);
            for (let i = 0; i < puntos.length; i++) {
                if (visitado[i]) continue;
                const racimo = [puntos[i]];
                visitado[i] = true;
                for (let j = i + 1; j < puntos.length; j++) {
                    if (visitado[j]) continue;
                    const dx = Math.abs(puntos[i].x - puntos[j].x), dy = Math.abs(puntos[i].y - puntos[j].y);
                    if (dx < ANCHO_RACIMO && dy < ALTO_RACIMO) {
                        racimo.push(puntos[j]);
                        visitado[j] = true;
                    }
                }
                racimos.push(racimo);
            }

            const marcadoresConNombre = [];
            racimos.forEach(function(racimo) {
                if (racimo.length === 1) {
                    const g = racimo[0].g;
                    const el = domMarcadorCielo(g);
                    const marcador = new maplibregl.Marker({ element: el, anchor: 'bottom' })
                        .setLngLat([g.lon, g.lat])
                        .addTo(mapa);
                    el.addEventListener('click', function() {
                        if (window.innerWidth < 640) {
                            abrirHojaCielo(g, mapa);
                            return;
                        }
                        // El popup se arma recién al tocar el marcador (no
                        // antes): así usa la posición en pantalla actual
                        // para decidir si conviene abrirlo hacia arriba o
                        // hacia abajo, y cuánto espacio real tiene. El alto
                        // máximo tiene que descontar, además del margen al
                        // borde: el propio "offset" del Popup (lo aleja del
                        // punto) y el relleno/flecha que MapLibre le agrega
                        // alrededor del contenido (no se puede medir antes
                        // de abrirlo, así que se usa un estimado generoso).
                        const OFFSET_POPUP = 24, CHROME_POPUP = 30;
                        const alto = mapa.getContainer().clientHeight;
                        const ALTO_MARCADOR = 55, MARGEN_BORDE = 16, ALTO_MINIMO = 120;
                        const puntoPantalla = mapa.project([g.lon, g.lat]);
                        const abrirHaciaArriba = puntoPantalla.y > alto / 2;
                        const espacioDisponible = abrirHaciaArriba
                            ? (puntoPantalla.y - ALTO_MARCADOR - OFFSET_POPUP - CHROME_POPUP - MARGEN_BORDE)
                            : (alto - puntoPantalla.y - OFFSET_POPUP - CHROME_POPUP - MARGEN_BORDE);
                        const alturaMaxima = Math.max(ALTO_MINIMO, espacioDisponible);
                        const popup = new maplibregl.Popup({
                            offset: OFFSET_POPUP,
                            closeButton: true,
                            maxWidth: '260px',
                            anchor: abrirHaciaArriba ? 'bottom' : 'top'
                        }).setDOMContent(construirPopupCielo(g, mapa, alturaMaxima));
                        popup.on('open', function() {
                            const elPopup = popup.getElement();
                            const cuerpoEl = elPopup.querySelector('.cuerpo-popup-cielo');
                            const encabezadoEl = elPopup.querySelector('.encabezado-popup-cielo');
                            if (!cuerpoEl) return;
                            cuerpoEl.scrollTop = 0;
                            // Con el encabezado ya medido de verdad (no
                            // estimado), el cuerpo se queda exactamente con
                            // lo que sobra: así entre los dos nunca superan
                            // la altura máxima calculada arriba.
                            if (encabezadoEl) {
                                const altoCuerpo = Math.max(60, Math.round(alturaMaxima) - encabezadoEl.offsetHeight);
                                cuerpoEl.style.maxHeight = altoCuerpo + 'px';
                            }
                        });
                        marcador.setPopup(popup).togglePopup();
                    });
                    marcadoresNubes3D.push(marcador);
                    const nombreEl = el.querySelector('.nombre-marcador-cielo');
                    if (nombreEl) marcadoresConNombre.push({ x: racimo[0].x, y: racimo[0].y, nombreEl: nombreEl });
                } else {
                    const gruposDelRacimo = racimo.map(function(p) { return p.g; });
                    const lon = racimo.reduce(function(s, p) { return s + p.g.lon; }, 0) / racimo.length;
                    const lat = racimo.reduce(function(s, p) { return s + p.g.lat; }, 0) / racimo.length;
                    const totalReportes = racimo.reduce(function(s, p) { return s + p.g.total; }, 0);
                    const el = domMarcadorRacimoCielo(gruposDelRacimo, totalReportes);
                    const marcador = new maplibregl.Marker({ element: el, anchor: 'bottom' })
                        .setLngLat([lon, lat])
                        .addTo(mapa);
                    el.addEventListener('click', function() {
                        const bounds = new maplibregl.LngLatBounds();
                        gruposDelRacimo.forEach(function(g) { bounds.extend([g.lon, g.lat]); });
                        mapa.fitBounds(bounds, { padding: 80, maxZoom: 17, duration: PREFIERE_MENOS_MOVIMIENTO ? 0 : 800 });
                    });
                    marcadoresNubes3D.push(marcador);
                }
            });

            // Nombres que se pisan (aunque no hayan quedado en el mismo
            // racimo, como EP 20/EP 34 a ~50px: el círculo no llega a
            // tocarse pero la etiqueta de 92px sí): se oculta el del que se
            // evaluó después, ya que el de al lado sigue visible.
            const ANCHO_NOMBRE = 92, ALTO_NOMBRE = 24;
            for (let i = 0; i < marcadoresConNombre.length; i++) {
                for (let j = i + 1; j < marcadoresConNombre.length; j++) {
                    const a = marcadoresConNombre[i], b = marcadoresConNombre[j];
                    if (b.nombreEl.style.display === 'none') continue;
                    if (Math.abs(a.x - b.x) < ANCHO_NOMBRE && Math.abs(a.y - b.y) < ALTO_NOMBRE) {
                        b.nombreEl.style.display = 'none';
                    }
                }
            }
        }
        function recalcularMarcadoresNubes() {
            if (mapa3D) agregarMarcadoresNubes(mapa3D, ultimosGruposConCielo);
        }

        // Tarjeta de título (máximo 2 renglones): una frase corta arriba
        // ("Hoy: parcialmente nublado") y la escuela en chico abajo, armadas
        // con los datos del período elegido (últimos 7 días, o un día puntual
        // si se usó el selector de día). Primero lluvia (lo más urgente de
        // mostrar), si no el cielo más repetido.
        function armarTituloMapa3D(grupos, reportes) {
            const elFrase = document.getElementById('titulo-mapa-3d-frase');
            const elEscuela = document.getElementById('titulo-mapa-3d-escuela');
            const prefijoPeriodo = mapa3DDia ? 'Ese día' : 'Hoy';
            const lluvias = reportes.filter(function(r) { return r.tipo === 'lluvia'; });
            if (lluvias.length > 0) {
                elFrase.textContent = prefijoPeriodo + ': ' + lluvias.length + ' reporte' + (lluvias.length === 1 ? '' : 's') + ' de lluvia';
                elEscuela.textContent = '';
                return;
            }
            const conCielo = grupos.filter(function(g) { return g.ultimoCielo; });
            if (conCielo.length > 0) {
                const porCategoria = {};
                conCielo.forEach(function(g) {
                    const octas = g.ultimoCielo.cielo.octas;
                    const cat = octas <= 1 ? 'despejado' : octas <= 5 ? 'parcialmente nublado' : octas <= 7 ? 'muy nublado' : 'cubierto';
                    (porCategoria[cat] = porCategoria[cat] || []).push(g.nombre);
                });
                const categorias = Object.keys(porCategoria).sort(function(a, b) { return porCategoria[b].length - porCategoria[a].length; });
                const top = categorias[0];
                elFrase.textContent = prefijoPeriodo + ': ' + top;
                elEscuela.textContent = porCategoria[top].slice(0, 2).join(' y ');
                return;
            }
            elFrase.textContent = mapa3DDia ? 'Sin reportes aprobados ese día' : 'Así reportan el clima las escuelas';
            elEscuela.textContent = '';
        }

        // Vista simple (2D, Leaflet): mismo agrupado que el mapa 3D, para cuando
        // no hay WebGL o el visitante prefiere no usarlo. Usa la misma capa
        // clara del IGN (para que diga "Malvinas" también acá).
        let mapaSimpleInstancia = null;
        function pintarMapaSimple(grupos) {
            if (mapaSimpleInstancia) { mapaSimpleInstancia.remove(); mapaSimpleInstancia = null; }
            const mapa = L.map('mapa-3d-simple', { scrollWheelZoom: false }).setView([CENTRO_MAPA_3D[1], CENTRO_MAPA_3D[0]], 8);
            mapaSimpleInstancia = mapa;
            capaArgenmap().addTo(mapa);
            grupos.forEach(function(g) {
                const marcador = L.circleMarker([g.lat, g.lon], {
                    radius: 8 + Math.min(12, g.total * 2),
                    color: '#fff', weight: 2, fillColor: colorDeGrupo(g), fillOpacity: 0.9
                }).addTo(mapa);
                const cont = document.createElement('div');
                const titulo = document.createElement('strong');
                titulo.textContent = g.nombre;
                cont.appendChild(titulo);
                cont.appendChild(document.createElement('br'));
                const texto = document.createElement('span');
                texto.textContent = g.total + ' reporte' + (g.total === 1 ? '' : 's') + ' esta semana';
                cont.appendChild(texto);
                marcador.bindPopup(cont);
            });
            if (grupos.length) {
                // Mismo motivo que en ajustarVistaAGrupos (mapa 3D): la
                // tarjeta de título/selector de día flota por encima de los
                // dos mapas (este y el 3D), así que acá también hace falta
                // más padding arriba para no taparle una escuela.
                mapa.fitBounds(grupos.map(function(g) { return [g.lat, g.lon]; }), {
                    paddingTopLeft: [50, window.innerWidth < 640 ? 150 : 130],
                    paddingBottomRight: [50, 80],
                    maxZoom: 12
                });
            }
        }

        // Estilo del mapa base: Argenmap del IGN, claro u oscuro.
        // "hayOscuro" ahora significa "usar el mapa oscuro ahora mismo" (de
        // noche, o forzado con el botón 🌙/☀️), no solo "¿está disponible el
        // tile oscuro?": de día se usa el claro tal cual, sin oscurecerlo a
        // mano (antes se oscurecía el claro como reemplazo del oscuro cuando
        // no estaba disponible; eso ya no tendría sentido de día).
        function estiloArgenmap(hayOscuro) {
            const capa = hayOscuro ? 'argenmap_oscuro' : 'capabaseargenmap';
            return {
                version: 8,
                sources: {
                    argenmap: {
                        type: 'raster',
                        // MapLibre no entiende "{-y}" (eso es sintaxis de
                        // Leaflet): con scheme:"tms" espera el token normal
                        // "{y}" y hace el volteo de fila él solo.
                        tiles: ['https://wms.ign.gob.ar/geoserver/gwc/service/tms/1.0.0/' + capa + '@EPSG%3A3857@png/{z}/{x}/{y}.png'],
                        tileSize: 256,
                        scheme: 'tms',
                        attribution: 'Instituto Geográfico Nacional'
                    }
                },
                layers: [{
                    id: 'argenmap',
                    type: 'raster',
                    source: 'argenmap'
                }]
            };
        }

        // De noche (hora Argentina) se usa el mapa oscuro del IGN; de día, el
        // claro. "modoOscuroManual" permite forzarlo con el botón 🌙/☀️
        // (null = automático, según la hora).
        function esDeNocheArgentina() {
            const hora = Number(new Intl.DateTimeFormat('en-US', {
                timeZone: 'America/Argentina/Buenos_Aires', hour: 'numeric', hour12: false
            }).format(new Date()));
            return hora < 7 || hora >= 20;
        }
        let hayTileOscuroDisponible = false;
        let modoOscuroManual = null;
        function hayQueMostrarOscuro() {
            if (!hayTileOscuroDisponible) return false;
            if (modoOscuroManual !== null) return modoOscuroManual;
            return esDeNocheArgentina();
        }

        // Ajusta la cámara a las escuelas con reportes del período (al cargar
        // y al cambiar de día/semana). Sin reportes, muestra el Gran La Plata.
        // Recalcula los racimos recién cuando la cámara termina de moverse
        // (moveend), no antes: mientras se mueve, los marcadores todavía
        // están en su posición de pantalla anterior.
        function ajustarVistaAGrupos(mapa, grupos) {
            function alAsentarse() { recalcularMarcadoresNubes(); }
            const sinAnimacion = PREFIERE_MENOS_MOVIMIENTO;
            if (!grupos.length) {
                if (sinAnimacion) { mapa.jumpTo({ center: CENTRO_MAPA_3D, zoom: 9 }); alAsentarse(); }
                else { mapa.flyTo({ center: CENTRO_MAPA_3D, zoom: 9, duration: 1200 }); mapa.once('moveend', alAsentarse); }
                return;
            }
            const bounds = new maplibregl.LngLatBounds();
            grupos.forEach(function(g) { bounds.extend([g.lon, g.lat]); });
            // Padding asimétrico: arriba hay que dejarle lugar a la tarjeta
            // de título + selector de día (más alto en celular, donde la
            // tarjeta ocupa más ancho relativo y se envuelve más); si no,
            // una escuela como San Vicente podía terminar tapada debajo.
            const padding = { top: window.innerWidth < 640 ? 150 : 130, bottom: 80, left: 50, right: 50 };
            mapa.fitBounds(bounds, { padding: padding, maxZoom: 12, duration: sinAnimacion ? 0 : 1200 });
            if (sinAnimacion) alAsentarse();
            else mapa.once('moveend', alAsentarse);
        }

        // Tema (claro/oscuro) de la tarjeta de título y del selector de día,
        // a juego con el tile del mapa: de noche casi igual que antes
        // (fondo oscuro semitransparente, texto blanco); de día, blanca casi
        // opaca con texto oscuro (si no, con el tile claro quedaba sin
        // contraste). Se llama una vez al iniciar y cada vez que se toca 🌙.
        function actualizarTemaMapa3D(hayOscuro) {
            const tarjeta = document.getElementById('tarjeta-titulo-mapa3d');
            if (!tarjeta) return;
            const frase = document.getElementById('titulo-mapa-3d-frase');
            const escuela = document.getElementById('titulo-mapa-3d-escuela');
            const label = document.getElementById('mapa-3d-dia-label');
            const flechas = [document.getElementById('btn-mapa3d-dia-anterior'), document.getElementById('btn-mapa3d-dia-siguiente')];
            if (hayOscuro) {
                tarjeta.className = 'max-w-[62%] sm:max-w-xs rounded-2xl px-4 py-3 shadow-lg pointer-events-none bg-slate-900/85 backdrop-blur-sm';
                frase.className = 'font-black leading-snug text-base md:text-xl line-clamp-2 text-white';
                escuela.className = 'text-[11px] md:text-xs font-bold mt-1 truncate text-slate-300';
                label.className = 'text-xs font-black px-3 py-1 rounded-full truncate text-white bg-black/40';
                flechas.forEach(function(b) { b.className = 'font-black text-sm w-7 h-7 rounded-full transition shrink-0 text-white bg-white/20 hover:bg-white/30'; });
            } else {
                tarjeta.className = 'max-w-[62%] sm:max-w-xs rounded-2xl px-4 py-3 shadow-lg pointer-events-none bg-white/90 backdrop-blur-sm';
                frase.className = 'font-black leading-snug text-base md:text-xl line-clamp-2 text-slate-900';
                escuela.className = 'text-[11px] md:text-xs font-bold mt-1 truncate text-slate-500';
                label.className = 'text-xs font-black px-3 py-1 rounded-full truncate text-slate-900 bg-slate-200';
                flechas.forEach(function(b) { b.className = 'font-black text-sm w-7 h-7 rounded-full transition shrink-0 text-slate-700 bg-slate-200 hover:bg-slate-300'; });
            }
        }

        let mapa3D = null;

        function iniciarMapa3D(hayOscuro, cuandoListo) {
            mapa3D = new maplibregl.Map({
                container: 'mapa-3d',
                style: estiloArgenmap(hayOscuro),
                center: CENTRO_MAPA_3D,
                zoom: 8.5,
                pitch: 0,
                bearing: 0,
                cooperativeGestures: true,
                attributionControl: false
            });
            // Atribución compacta (un "ⓘ" que se despliega) en vez de la franja
            // de texto completa, que en el celular quedaba atrás del botón.
            mapa3D.addControl(new maplibregl.AttributionControl({ compact: true }));
            // La distancia en píxeles entre dos marcadores cambia con el
            // zoom/paneo: hay que rearmar los racimos cada vez que la cámara
            // termina de moverse (incluye el vuelo inicial y el fitBounds a
            // las escuelas con reportes). Antes el mapa rotaba solo (bearing
            // automático): eso iba desactualizando los racimos todo el
            // tiempo sin que terminara nunca de "asentarse", además de marear
            // y gastar batería; ahora el bearing queda fijo (-15) y quien
            // quiera lo gira a mano con el mapa.
            mapa3D.on('moveend', recalcularMarcadoresNubes);
            mapa3D.on('load', function() {
                // pitch 12 (antes 28, antes de eso 50): con más inclinación,
                // una columna lejos del centro de la cámara se ve corrida de
                // su propia nube/sol flotante (son dos objetos distintos: la
                // columna es 3D, el marcador es 2D y queda siempre al nivel
                // del suelo).
                if (PREFIERE_MENOS_MOVIMIENTO) {
                    mapa3D.jumpTo({ center: CENTRO_MAPA_3D, zoom: 9.8, pitch: 12, bearing: -15 });
                } else {
                    mapa3D.flyTo({ center: CENTRO_MAPA_3D, zoom: 9.8, pitch: 12, bearing: -15, duration: 2500, curve: 1.4 });
                }
                cuandoListo();
            });
        }

        // Selector de día del mapa 3D: null = "últimos 7 días" (default, como
        // siempre); una fecha YYYY-MM-DD (hora argentina) = un día puntual.
        let mapa3DDia = null;
        function hoyArgentina() { return diaArgentina(new Date().toISOString()); }
        function sumarDiasYYYYMMDD(yyyymmdd, delta) {
            const d = new Date(yyyymmdd + 'T12:00:00'); // mediodía local: inmune a husos horarios al sumar/restar días
            d.setDate(d.getDate() + delta);
            return aYYYYMMDD(d);
        }

        function iniciarMapaDeReportes3D() {
            const soportaWebGL = !!window.maplibregl && hayWebGL();
            const boton = document.getElementById('btn-vista-3d');
            const estado = document.getElementById('mapa-3d-estado');
            const btnDiaAnterior = document.getElementById('btn-mapa3d-dia-anterior');
            const btnDiaSiguiente = document.getElementById('btn-mapa3d-dia-siguiente');
            const labelDia = document.getElementById('mapa-3d-dia-label');
            const btnNoche = document.getElementById('btn-mapa3d-noche');
            const btnLeyenda = document.getElementById('btn-mapa3d-leyenda');
            const panelLeyenda = document.getElementById('panel-mapa3d-leyenda');

            actualizarTemaMapa3D(false);

            if (!soportaWebGL) {
                boton.classList.add('hidden');
                btnNoche.classList.add('hidden');
                document.getElementById('mapa-3d').classList.add('hidden');
                document.getElementById('mapa-3d-simple').classList.remove('hidden');
            } else {
                boton.addEventListener('click', function() {
                    const mostrando3D = !document.getElementById('mapa-3d').classList.contains('hidden');
                    document.getElementById('mapa-3d').classList.toggle('hidden', mostrando3D);
                    document.getElementById('mapa-3d-simple').classList.toggle('hidden', !mostrando3D);
                    boton.textContent = mostrando3D ? 'Vista 3D' : 'Vista simple';
                    if (mostrando3D && mapaSimpleInstancia) setTimeout(function() { mapaSimpleInstancia.invalidateSize(); }, 50);
                    if (!mostrando3D && mapa3D) setTimeout(function() { mapa3D.resize(); }, 50);
                });
                btnNoche.addEventListener('click', function() {
                    // Ciclo: automático (según la hora) -> forzar de día -> forzar de noche -> automático...
                    modoOscuroManual = modoOscuroManual === null ? false : (modoOscuroManual === false ? true : null);
                    actualizarBotonNoche();
                    actualizarTemaMapa3D(hayQueMostrarOscuro());
                    if (mapa3D) mapa3D.setStyle(estiloArgenmap(hayQueMostrarOscuro()));
                });
            }

            function actualizarBotonNoche() {
                const oscuro = hayQueMostrarOscuro();
                btnNoche.textContent = oscuro ? '☀️' : '🌙';
                btnNoche.title = modoOscuroManual === null
                    ? 'Automático (según la hora) · tocá para forzar ' + (oscuro ? 'de día' : 'de noche')
                    : 'Forzado ' + (oscuro ? 'de noche' : 'de día') + ' · tocá para volver a automático';
            }

            btnLeyenda.addEventListener('click', function() { panelLeyenda.classList.toggle('hidden'); });
            document.addEventListener('click', function(e) {
                if (!panelLeyenda.contains(e.target) && e.target !== btnLeyenda) panelLeyenda.classList.add('hidden');
            });

            function actualizarLabelDia() {
                if (!mapa3DDia) {
                    labelDia.textContent = 'Últimos 7 días';
                } else if (mapa3DDia === hoyArgentina()) {
                    labelDia.textContent = 'Hoy';
                } else {
                    labelDia.textContent = new Date(mapa3DDia + 'T12:00:00').toLocaleDateString('es-AR', { day: 'numeric', month: 'long' });
                }
                // No se puede ir "a futuro": la flecha de avanzar solo existe
                // para volver desde un día pasado hacia los últimos 7 días.
                btnDiaSiguiente.style.opacity = mapa3DDia ? '1' : '0.4';
                btnDiaSiguiente.style.cursor = mapa3DDia ? 'pointer' : 'default';
            }

            function cargarDatos() {
                estado.textContent = 'Cargando reportes...';
                estado.classList.remove('hidden');
                const url = mapa3DDia
                    ? SERVIDOR_URL + '/api/comunidad/reportes?desde=' + mapa3DDia + '&hasta=' + mapa3DDia
                    : SERVIDOR_URL + '/api/comunidad/reportes?dias=7';
                fetch(url)
                    .then(function(r) { return r.json(); })
                    .then(function(reportes) {
                        const grupos = agruparReportesPorEscuela(reportes);
                        armarTituloMapa3D(grupos, reportes);
                        pintarMapaSimple(grupos);
                        if (soportaWebGL && mapa3D) {
                            ultimosGruposConCielo = grupos.filter(function(g) { return g.ultimoCielo; });
                            agregarMarcadoresNubes(mapa3D, ultimosGruposConCielo);
                            ajustarVistaAGrupos(mapa3D, grupos);
                        }
                        estado.classList.add('hidden');
                        actualizarLabelDia();
                    })
                    .catch(function(err) {
                        console.error('No se pudieron cargar los reportes para el mapa de la comunidad', err);
                        estado.textContent = 'No se pudo conectar con el servidor.';
                    });
            }

            btnDiaAnterior.addEventListener('click', function() {
                mapa3DDia = sumarDiasYYYYMMDD(mapa3DDia || hoyArgentina(), -1);
                cargarDatos();
            });
            btnDiaSiguiente.addEventListener('click', function() {
                if (!mapa3DDia) return; // ya se está mostrando lo más reciente
                const siguiente = sumarDiasYYYYMMDD(mapa3DDia, 1);
                mapa3DDia = siguiente >= hoyArgentina() ? null : siguiente;
                cargarDatos();
            });

            if (soportaWebGL) {
                fetch('https://wms.ign.gob.ar/geoserver/gwc/service/tms/1.0.0/argenmap_oscuro@EPSG%3A3857@png/0/0/0.png', { method: 'HEAD' })
                    .then(function(r) { return r.ok; })
                    .catch(function() { return false; })
                    .then(function(disponible) {
                        hayTileOscuroDisponible = disponible;
                        actualizarBotonNoche();
                        actualizarTemaMapa3D(hayQueMostrarOscuro());
                        iniciarMapa3D(hayQueMostrarOscuro(), cargarDatos);
                    });
            } else {
                cargarDatos();
            }
        }
