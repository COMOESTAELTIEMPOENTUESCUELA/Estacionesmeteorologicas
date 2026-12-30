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

        // Hexágono de ~radioKm de radio alrededor de (lat, lon), para la base de
        // cada columna. La longitud se corrige por cos(lat) porque los grados de
        // longitud se achican cerca de los polos (no hace falta en latitudes
        // bajas, pero a -35° ya se nota un poco).
        function hexagonoGeoJSON(lat, lon, radioKm) {
            const radioLat = radioKm / 111.32;
            const radioLon = radioKm / (111.32 * Math.cos(lat * Math.PI / 180));
            const puntos = [];
            for (let i = 0; i < 6; i++) {
                const angulo = (Math.PI / 3) * i;
                puntos.push([lon + radioLon * Math.sin(angulo), lat + radioLat * Math.cos(angulo)]);
            }
            puntos.push(puntos[0]);
            return { type: 'Polygon', coordinates: [puntos] };
        }

        function construirFuenteColumnas(grupos) {
            return {
                type: 'FeatureCollection',
                features: grupos.map(function(g, i) {
                    return {
                        type: 'Feature',
                        id: i,
                        // Achicado a propósito (antes 600-3000, antes de eso
                        // 1500-12000): la columna es 3D y la nube/sol flotante
                        // es un marcador 2D anclado al nivel del suelo; cuanto
                        // más alta la columna, más corrida se ve una de otra
                        // por la perspectiva del mapa inclinado.
                        properties: { height: Math.min(800, 200 + (g.total - 1) * 120), color: colorDeGrupo(g) },
                        geometry: hexagonoGeoJSON(g.lat, g.lon, 2)
                    };
                })
            };
        }

        function agregarColumnas(mapa, grupos) {
            const fuente = construirFuenteColumnas(grupos);
            if (mapa.getSource('columnas-escuelas')) {
                mapa.getSource('columnas-escuelas').setData(fuente);
            } else {
                mapa.addSource('columnas-escuelas', { type: 'geojson', data: fuente });
                mapa.addLayer({
                    id: 'columnas-escuelas',
                    type: 'fill-extrusion',
                    source: 'columnas-escuelas',
                    paint: {
                        'fill-extrusion-color': ['get', 'color'],
                        'fill-extrusion-height': PREFIERE_MENOS_MOVIMIENTO
                            ? ['get', 'height']
                            : ['interpolate', ['linear'], ['feature-state', 'crecimiento'], 0, 0, 1, ['get', 'height']],
                        'fill-extrusion-opacity': 0.85,
                        'fill-extrusion-base': 0
                    }
                });
            }
            if (!PREFIERE_MENOS_MOVIMIENTO) animarCrecimientoColumnas(mapa, fuente.features.length);
        }

        function animarCrecimientoColumnas(mapa, cantidad) {
            const inicio = performance.now();
            const duracion = 1200;
            function paso(ahora) {
                const t = Math.min(1, (ahora - inicio) / duracion);
                const suavizado = 1 - Math.pow(1 - t, 3); // ease-out cúbico
                for (let i = 0; i < cantidad; i++) {
                    mapa.setFeatureState({ source: 'columnas-escuelas', id: i }, { crecimiento: suavizado });
                }
                if (t < 1) requestAnimationFrame(paso);
            }
            requestAnimationFrame(paso);
        }

        // Arma el contenido del popup de una nube/sol a mano (con textContent),
        // no con innerHTML: el nombre de la escuela puede venir de texto libre
        // ("otro lugar") y no queremos que se interprete como HTML.
        function construirPopupCielo(g) {
            const cont = document.createElement('div');
            const dibujo = document.createElement('div');
            dibujo.innerHTML = dibujarCieloSVG(g.ultimoCielo); // SVG armado por nosotros, no por el usuario
            cont.appendChild(dibujo);

            const titulo = document.createElement('strong');
            titulo.textContent = g.nombre;
            cont.appendChild(titulo);
            cont.appendChild(document.createElement('br'));

            const nombreNube = (NUBES.find(function(n) { return g.ultimoCielo.cielo.nubes.indexOf(n.slug) !== -1; }) || {}).facil;
            if (nombreNube) {
                const pNube = document.createElement('span');
                pNube.textContent = nombreNube;
                cont.appendChild(pNube);
                cont.appendChild(document.createElement('br'));
            }

            const pHora = document.createElement('span');
            pHora.style.color = '#64748b';
            pHora.textContent = new Date(g.ultimoCielo.ts).toLocaleTimeString('es-AR', {
                hour: '2-digit', minute: '2-digit', timeZone: 'America/Argentina/Buenos_Aires'
            }) + ' hs';
            cont.appendChild(pHora);

            // Mini-historial: hasta 3 fotos de cielo de este lugar (no solo la
            // última), para ver de un vistazo cómo fue cambiando.
            const fotosCielo = g.reportes
                .filter(function(r) { return r.tipo === 'cielo' && r.foto_url; })
                .slice(0, 3);
            if (fotosCielo.length) {
                const filaFotos = document.createElement('div');
                filaFotos.style.cssText = 'display:flex;gap:4px;margin-top:6px;';
                fotosCielo.forEach(function(r) {
                    const img = document.createElement('img');
                    img.src = SERVIDOR_URL + r.foto_url;
                    img.alt = '';
                    img.draggable = false;
                    img.className = 'reporte-foto';
                    img.title = horaArgentina(r.ts) + ' hs';
                    img.style.cssText = 'flex:1;min-width:0;height:70px;object-fit:cover;border-radius:8px;display:block;cursor:zoom-in;';
                    filaFotos.appendChild(img);
                });
                cont.appendChild(filaFotos);
            }

            if (g.ultimoCielo.resumen) {
                const pResumen = document.createElement('div');
                pResumen.style.cssText = 'font-size:12px;color:#475569;margin-top:6px;';
                pResumen.textContent = g.ultimoCielo.resumen;
                cont.appendChild(pResumen);
            }

            const seccionSatelite = domSeccionSatelite(g.ultimoCielo);
            if (seccionSatelite) cont.appendChild(seccionSatelite);

            const idEscuela = g.reportes[0].escuela;
            const nombreEma = EMA_POR_PLANILLA[idAPlanilla[idEscuela]];
            if (nombreEma) {
                const linkEma = document.createElement('a');
                linkEma.href = 'red-meteorologica.html?estacion=' + encodeURIComponent(nombreEma);
                linkEma.textContent = '📡 Ver estación en vivo';
                linkEma.style.cssText = 'display:block;margin-top:8px;font-size:12px;font-weight:700;color:#0ea5e9;text-decoration:underline;';
                cont.appendChild(linkEma);
            }

            const btnMas = document.createElement('button');
            btnMas.type = 'button';
            btnMas.textContent = g.total > 1 ? ('Ver detalle (+' + (g.total - 1) + ' más de este lugar)') : 'Ver detalle';
            btnMas.style.cssText = 'margin-top:6px;font-size:12px;font-weight:700;color:#2563eb;background:none;border:none;padding:0;cursor:pointer;text-decoration:underline;';
            btnMas.addEventListener('click', function(e) {
                e.stopPropagation();
                abrirDetalleReporte(g.ultimoCielo);
            });
            cont.appendChild(btnMas);

            return cont;
        }

        let marcadoresNubes3D = [];
        function agregarMarcadoresNubes(mapa, grupos) {
            marcadoresNubes3D.forEach(function(m) { m.remove(); });
            marcadoresNubes3D = [];

            grupos.forEach(function(g) {
                if (!g.ultimoCielo) return;
                const octas = g.ultimoCielo.cielo.octas;
                const esDespejado = octas <= 2;
                // Un solo ícono por escuela (más grande cuantas más octas), no
                // uno por octavo: con varias escuelas cerca, varios íconos por
                // marcador se superponían entre escuelas vecinas.
                const el = document.createElement('div');
                el.className = 'marcador-cielo-3d';
                el.style.position = 'relative';
                const span = document.createElement('span');
                span.textContent = esDespejado ? '☀️' : '☁️';
                span.style.fontSize = (18 + octas * 2) + 'px';
                el.appendChild(span);
                if (g.ultimoCielo.foto_url) {
                    const insigniaFoto = document.createElement('span');
                    insigniaFoto.textContent = '📷';
                    insigniaFoto.title = 'Este reporte tiene foto';
                    insigniaFoto.style.cssText = 'position:absolute;top:-4px;right:-6px;font-size:12px;filter:drop-shadow(0 1px 1px rgba(0,0,0,.5));';
                    el.appendChild(insigniaFoto);
                }
                const marcador = new maplibregl.Marker({ element: el, anchor: 'bottom' })
                    .setLngLat([g.lon, g.lat])
                    .addTo(mapa);
                const popup = new maplibregl.Popup({ offset: 20, closeButton: true, maxWidth: '240px' })
                    .setDOMContent(construirPopupCielo(g));
                el.addEventListener('click', function() { marcador.setPopup(popup).togglePopup(); });
                marcadoresNubes3D.push(marcador);
            });
        }

        // Título grande armado con los datos del período elegido (últimos 7
        // días, o un día puntual si se usó el selector de día): primero
        // lluvia (lo más urgente de mostrar), si no el cielo más repetido.
        function armarTituloMapa3D(grupos, reportes) {
            const el = document.getElementById('titulo-mapa-3d');
            const prefijoPeriodo = mapa3DDia ? 'Ese día' : 'Esta semana';
            const lluvias = reportes.filter(function(r) { return r.tipo === 'lluvia'; });
            if (lluvias.length > 0) {
                el.textContent = prefijoPeriodo + ': ' + lluvias.length + ' reporte' + (lluvias.length === 1 ? '' : 's') + ' de lluvia';
                return;
            }
            const conCielo = grupos.filter(function(g) { return g.ultimoCielo; });
            if (conCielo.length > 0) {
                const porCategoria = {};
                conCielo.forEach(function(g) {
                    const octas = g.ultimoCielo.cielo.octas;
                    const cat = octas <= 2 ? 'cielo despejado' : octas <= 5 ? 'cielo parcialmente nublado' : 'cielo cubierto';
                    (porCategoria[cat] = porCategoria[cat] || []).push(g.nombre);
                });
                const categorias = Object.keys(porCategoria).sort(function(a, b) { return porCategoria[b].length - porCategoria[a].length; });
                const top = categorias[0];
                const escuelas = porCategoria[top].slice(0, 2).join(' y ');
                const comoSeDice = mapa3DDia ? 'Ese día en las escuelas' : 'Hoy en las escuelas';
                el.textContent = comoSeDice + ': ' + top + ' en ' + escuelas;
                return;
            }
            el.textContent = mapa3DDia ? 'Sin reportes aprobados ese día' : 'Así reportan el clima las escuelas del proyecto';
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
        }

        // Estilo del mapa base: Argenmap oscuro del IGN (o la versión clara,
        // oscurecida a mano, si la oscura no estuviera disponible).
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
                    source: 'argenmap',
                    paint: hayOscuro ? {} : {
                        'raster-brightness-max': 0.45,
                        'raster-saturation': -0.4,
                        'raster-contrast': 0.1
                    }
                }]
            };
        }

        let mapa3D = null;
        let rotandoMapa3D = false;
        function iniciarRotacionLenta() {
            if (PREFIERE_MENOS_MOVIMIENTO || rotandoMapa3D || !mapa3D) return;
            rotandoMapa3D = true;
            function paso() {
                if (!rotandoMapa3D) return;
                mapa3D.setBearing(mapa3D.getBearing() + 0.03);
                requestAnimationFrame(paso);
            }
            requestAnimationFrame(paso);
        }
        function detenerRotacionLenta() { rotandoMapa3D = false; }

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
            ['dragstart', 'zoomstart', 'rotatestart', 'pitchstart'].forEach(function(ev) {
                mapa3D.on(ev, detenerRotacionLenta);
            });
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
                    mapa3D.once('moveend', iniciarRotacionLenta);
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

            if (!soportaWebGL) {
                boton.classList.add('hidden');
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
            }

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
                            agregarColumnas(mapa3D, grupos);
                            agregarMarcadoresNubes(mapa3D, grupos);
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
                    .then(function(hayOscuro) { iniciarMapa3D(hayOscuro, cargarDatos); });
            } else {
                cargarDatos();
            }
        }
