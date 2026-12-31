        function agregarEscuelasAlMapa(mapa, onClick) {
            const icono = L.divIcon({
                html: '<div style="background:#ffffff;border:2px solid #1e293b;border-radius:9999px;width:26px;height:26px;display:flex;align-items:center;justify-content:center;font-size:14px;box-shadow:0 2px 4px rgba(0,0,0,0.3);">🏫</div>',
                className: '',
                iconSize: [26, 26],
                iconAnchor: [13, 13]
            });
            ESCUELAS.forEach(function(esc) {
                const marcador = L.marker(esc.c, { icon: icono, zIndexOffset: -1000 })
                    .addTo(mapa)
                    .bindPopup('<b>' + esc.n + '</b>')
                    .bindTooltip(esc.n, { direction: 'top', offset: [0, -14], className: 'tooltip-escuela' });
                if (onClick) {
                    marcador.on('click', function() { onClick(esc); });
                }
            });
        }

        // Nombres cortos fijos (recortar el nombre completo con "…" dejaba
        // escuelas indistinguibles, ej. "EP N°23 (Los Ta…" y "EP N°20 / ES
        // N°…"). Clave = "planilla" (el mismo valor del <select> del
        // formulario, ver planillaAId/idAPlanilla). Lo usan la grilla de la
        // cronología y los marcadores del mapa de reportes.
        const NOMBRE_CORTO_POR_PLANILLA = {
            'EP 10': 'EP 10 Arditi',
            'EP 2': 'EP 2 Monte Veloz',
            'EP 20 / ES 7': 'EP 20 La Hermosura',
            'EP 21': 'EP 21 Starace',
            'EP 23 Bavio': 'EP 23 Bavío',
            'EP 23 Los Talas': 'EP 23 Los Talas',
            'EP 24': 'EP 24 Payró',
            'EP 26': 'EP 26 Vergara',
            'EP 27': 'EP 27 El Destino',
            'EP 34': 'EP 34 Malagamba',
            'San Vicente': 'San Vicente de Paul'
        };
        function nombreCortoEscuela(idEscuela, nombreCompleto) {
            const planilla = idAPlanilla[idEscuela];
            if (planilla && NOMBRE_CORTO_POR_PLANILLA[planilla]) return NOMBRE_CORTO_POR_PLANILLA[planilla];
            return nombreCompleto || 'Otro lugar';
        }

        function capaArgenmap() {
            return L.tileLayer('https://wms.ign.gob.ar/geoserver/gwc/service/tms/1.0.0/capabaseargenmap@EPSG%3A3857@png/{z}/{x}/{-y}.png', {
                attribution: 'Instituto Geográfico Nacional',
                tms: true,
                maxZoom: 18
            });
        }

        // Mapa del formulario: tocarlo marca el lugar exacto del reporte.
        function formatearFecha(fechaISO) {
            const f = new Date(fechaISO);
            if (isNaN(f)) return '';
            return f.toLocaleDateString('es-AR', { day: 'numeric', month: 'long' });
        }

        // "escuela_nombre" y "resumen" pueden venir de texto libre que alguien
        // escribió (reporte de "otro lugar", o el resumen de cualquier reporte):
        // nunca se arman como HTML directo, siempre se escapan antes.
        function escaparHtml(v) {
            const d = document.createElement('div');
            d.textContent = v == null ? '' : String(v);
            return d.innerHTML;
        }

        // ── 🛰️ Comparación con el satélite GOES-19 (campo "satelite" de cada
        // reporte de cielo: null si no hay comparación, o {sat_octas, altura_km,
        // nivel, fase, cobertura, nivel_coincide, mensaje}). ─────────────────
        function barraOctas(n) {
            n = Math.max(0, Math.min(8, Math.round(n)));
            return '●'.repeat(n) + '○'.repeat(8 - n);
        }
        // Versión en texto (HTML armado por nosotros, con el mensaje del
        // servidor siempre escapado): para los popups de Leaflet, que se arman
        // con strings. "r" es el reporte completo (tipo cielo).
        function htmlSeccionSatelite(r) {
            const sat = r.satelite;
            if (!sat) return '';
            const coincide = sat.cobertura === 'coincide';
            const colorFondo = coincide ? '#dcfce7' : '#fef3c7';
            const colorBorde = coincide ? '#16a34a' : '#d97706';
            const nuestras = r.cielo ? r.cielo.octas : null;
            return '<div style="margin-top:8px;padding:8px;border-radius:10px;font-size:11px;background:' + colorFondo + ';border:2px solid ' + colorBorde + ';">' +
                '<strong>🛰️ Vos y el satélite</strong><br>' +
                '<span>' + escaparHtml(sat.mensaje || '') + '</span><br>' +
                (nuestras != null ? 'Ustedes vieron ' + nuestras + '/8: ' + barraOctas(nuestras) + '<br>' : '') +
                'El satélite vio ' + sat.sat_octas + '/8: ' + barraOctas(sat.sat_octas) +
                '<div style="font-size:9px;font-style:italic;color:#94a3b8;margin-top:4px;">GOES-19 (NOAA)</div>' +
                '</div>';
        }
        // Versión en DOM (textContent, sin innerHTML): para los popups del
        // mapa 3D y el detalle de la cronología, que ya se arman a mano.
        function domSeccionSatelite(r) {
            const sat = r.satelite;
            if (!sat) return null;
            const coincide = sat.cobertura === 'coincide';
            const cont = document.createElement('div');
            cont.style.cssText = 'margin-top:8px;padding:8px;border-radius:10px;font-size:11px;' +
                'background:' + (coincide ? '#dcfce7' : '#fef3c7') + ';border:2px solid ' + (coincide ? '#16a34a' : '#d97706') + ';';
            const titulo = document.createElement('strong');
            titulo.textContent = '🛰️ Vos y el satélite';
            cont.appendChild(titulo);
            cont.appendChild(document.createElement('br'));
            const mensaje = document.createElement('span');
            mensaje.textContent = sat.mensaje || '';
            cont.appendChild(mensaje);
            cont.appendChild(document.createElement('br'));
            if (r.cielo) {
                const nuestras = document.createElement('div');
                nuestras.textContent = 'Ustedes vieron ' + r.cielo.octas + '/8: ' + barraOctas(r.cielo.octas);
                cont.appendChild(nuestras);
            }
            const satEl = document.createElement('div');
            satEl.textContent = 'El satélite vio ' + sat.sat_octas + '/8: ' + barraOctas(sat.sat_octas);
            cont.appendChild(satEl);
            const cita = document.createElement('div');
            cita.style.cssText = 'font-size:9px;font-style:italic;color:#94a3b8;margin-top:4px;';
            cita.textContent = 'GOES-19 (NOAA)';
            cont.appendChild(cita);
            return cont;
        }

        function esDeHoy(fechaISO) {
            const f = new Date(fechaISO);
            const hoy = new Date();
            return !isNaN(f) &&
                f.getFullYear() === hoy.getFullYear() &&
                f.getMonth() === hoy.getMonth() &&
                f.getDate() === hoy.getDate();
        }

        // Campos del reporte tal como los devuelve el servidor (ver
        // servidor/docs/08-comunidad.md): id, ts, tipo, escuela, escuela_nombre,
        // lat, lon, cielo, lluvia_mm, instrumento, periodo, resumen, foto_url.
        // A propósito NO viene ningún nombre de persona: la página pública solo
        // muestra la escuela, nunca quién mandó el reporte.
        function urlFoto(r) {
            return r.foto_url ? SERVIDOR_URL + r.foto_url : '';
        }

        // ── CIELO: posición solar y dibujo del cielo (mapa de ejemplo) ───────
        // Fórmulas estándar de posición solar (declinación de Cooper + ecuación
        // del tiempo aproximada + ángulo horario): error típico menor a 1°, de
        // sobra para un dibujo esquemático (no para navegación astronómica).
        function diaDelAnio(fecha) {
            const inicio = new Date(fecha.getFullYear(), 0, 1);
            return Math.floor((fecha - inicio) / 86400000) + 1;
        }

        function posicionSolar(lat, lon, fechaLocal) {
            const rad = Math.PI / 180;
            const n = diaDelAnio(fechaLocal);

            // 1) Declinación solar: cuánto se "inclina" el sol hacia el hemisferio
            //    norte o sur según la época del año (más alto en verano).
            const declinacion = 23.45 * Math.sin(rad * (360 / 365) * (284 + n));

            // 2) Ecuación del tiempo: el sol se adelanta o atrasa unos minutos
            //    respecto del reloj a lo largo del año (la órbita no es un círculo
            //    perfecto ni a velocidad constante).
            const B = rad * (360 / 365) * (n - 81);
            const eot = 9.87 * Math.sin(2 * B) - 7.53 * Math.cos(B) - 1.5 * Math.sin(B); // minutos

            // 3) Hora solar real del lugar: corrige el huso horario usado contra
            //    la longitud exacta (Magdalena no está justo en el meridiano de
            //    referencia de UTC-3) más la ecuación del tiempo.
            const meridianoHuso = 15 * TIMEZONE_ARGENTINA;
            const correccionMin = 4 * (lon - meridianoHuso) + eot;
            const horaLocal = fechaLocal.getHours() + fechaLocal.getMinutes() / 60;
            const horaSolar = horaLocal + correccionMin / 60;

            // 4) Ángulo horario: 0° al mediodía solar, 15° por cada hora de diferencia.
            const anguloHorario = 15 * (horaSolar - 12);

            // 5) Con la latitud del lugar, la altura (elevación) y el azimut del sol.
            const latR = lat * rad, decR = declinacion * rad, haR = anguloHorario * rad;
            const elevacionR = Math.asin(Math.sin(decR) * Math.sin(latR) + Math.cos(decR) * Math.cos(latR) * Math.cos(haR));
            let cosAz = (Math.sin(decR) - Math.sin(latR) * Math.sin(elevacionR)) / (Math.cos(latR) * Math.cos(elevacionR));
            cosAz = Math.max(-1, Math.min(1, cosAz)); // recorte por errores de redondeo cerca de ±1
            let azimut = Math.acos(cosAz) / rad;
            if (anguloHorario > 0) azimut = 360 - azimut;

            return { elevacion: elevacionR / rad, azimut: azimut };
        }

        // Dibuja un cielo esquemático en SVG para el popup: color de fondo según
        // si el sol está sobre el horizonte, el sol ubicado en su altura/azimut
        // real, y una nube ovalada por cada octavo tapado.
        function dibujarCieloSVG(reporte) {
            const fecha = new Date(reporte.ts);
            const cielo = reporte.cielo;
            const pos = posicionSolar(reporte.lat, reporte.lon, fecha);
            const esDeNoche = pos.elevacion < 0;
            const colorCielo = esDeNoche ? '#0f172a' : '#7dd3fc';

            let astro;
            if (esDeNoche) {
                // De noche no calculamos la posición real de la luna (requiere
                // otra serie de fórmulas, bastante más largas que las del sol):
                // solo mostramos que es de noche, con una luna decorativa.
                astro = '<circle cx="170" cy="20" r="9" fill="#e2e8f0"></circle>' +
                    '<circle cx="30" cy="15" r="1.5" fill="#fff"></circle>' +
                    '<circle cx="70" cy="30" r="1.5" fill="#fff"></circle>' +
                    '<circle cx="110" cy="12" r="1.5" fill="#fff"></circle>';
            } else {
                // El azimut (0-360°, desde el norte) se reparte en el ancho del
                // dibujo -no es una proyección geográfica exacta, es un esquema-,
                // y la altura sí es la elevación solar real (90° = arriba de
                // todo, 0° = en el horizonte).
                const x = (pos.azimut / 360) * 200;
                const y = 95 - (pos.elevacion / 90) * 85;
                astro = '<circle cx="' + x + '" cy="' + y + '" r="10" fill="#fbbf24"></circle>';
            }

            let nubesHtml = '';
            const colorNube = (NUBES.find(function(n) { return cielo.nubes.indexOf(n.slug) !== -1; }) || {}).color || '#e2e8f0';
            for (let i = 0; i < cielo.octas; i++) {
                const cx = 14 + (i % 8) * 24;
                const cy = 18 + (i % 3) * 11;
                nubesHtml += '<ellipse cx="' + cx + '" cy="' + cy + '" rx="16" ry="9" fill="' + colorNube + '" opacity="0.9" stroke="#64748b" stroke-width="1"></ellipse>';
            }

            return '<svg viewBox="0 0 200 100" width="220" height="110" style="border-radius:12px;display:block;margin-bottom:8px;">' +
                '<rect x="0" y="0" width="200" height="100" fill="' + colorCielo + '"></rect>' +
                astro + nubesHtml +
                '<rect x="0" y="95" width="200" height="5" fill="#15803d"></rect>' +
                '</svg>';
        }

        function horaArgentina(iso) {
            return new Intl.DateTimeFormat('es-AR', { timeZone: 'America/Argentina/Buenos_Aires', hour: '2-digit', minute: '2-digit', hour12: false }).format(new Date(iso));
        }
        function diaArgentina(iso) {
            return new Date(iso).toLocaleDateString('en-CA', { timeZone: 'America/Argentina/Buenos_Aires' }); // en-CA = YYYY-MM-DD
        }
        function horaDelDiaArgentina(iso) {
            const partes = new Intl.DateTimeFormat('en-US', { timeZone: 'America/Argentina/Buenos_Aires', hour: 'numeric', hour12: false }).formatToParts(new Date(iso));
            const p = partes.find(function(x) { return x.type === 'hour'; });
            return p ? Number(p.value) : new Date(iso).getHours();
        }
        // Mañana 6-12, tarde 12-19, noche 19-6 (no vino un corte exacto en el
        // pedido, elegimos estos por ser los más usuales en reportes del SMN).
        function franjaDelDia(iso) {
            const h = horaDelDiaArgentina(iso);
            if (h >= 6 && h < 12) return 'manana';
            if (h >= 12 && h < 19) return 'tarde';
            return 'noche';
        }

        function aYYYYMMDD(d) {
            return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
        }

