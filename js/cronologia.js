        // ── 📅 ASÍ ESTUVO EL CIELO: cronología (semana en grilla / por evento) ──
        const TIPOS_EVENTO_CRON = ['lluvia', 'rocio', 'escarcha', 'niebla', 'granizo'];
        const ICONO_TIPO_CRON = { lluvia: '🌧️', rocio: '💧', escarcha: '❄️', niebla: '🌫️', granizo: '🧊', otro: '📝' };
        const EXPLICACION_EVENTO_CRON = {
            rocio: 'El aire se enfría de noche hasta el "punto de rocío", y el vapor de agua se condensa en gotitas sobre el pasto y las hojas.',
            escarcha: 'Es como el rocío, pero el aire se enfría por debajo de los 0°C: el agua se congela apenas se forma, y queda blanca.',
            niebla: 'Es una nube, pero apoyada en el suelo: se forma cuando el aire cerca de la tierra se enfría mucho y el vapor se condensa en gotitas que flotan.',
            granizo: 'Dentro de una nube de tormenta, gotitas de agua suben y bajan con el viento y se van congelando en capas, hasta que pesan demasiado y caen.',
            lluvia: 'Las gotitas de agua de las nubes se juntan entre sí hasta que son demasiado pesadas para flotar, y caen.'
        };

        // Todas las horas se muestran y se agrupan en hora Argentina, nunca en
        // UTC (que es como viene "ts" del servidor) ni en la hora del navegador
        // de quien mira la página.
        function urlReportesPeriodo(opciones) {
            const params = new URLSearchParams();
            if (opciones.desde) { params.set('desde', opciones.desde); params.set('hasta', opciones.hasta); }
            else params.set('dias', opciones.dias || 7);
            if (opciones.tipo) params.set('tipo', opciones.tipo);
            if (opciones.escuela) params.set('escuela', opciones.escuela);
            return SERVIDOR_URL + '/api/comunidad/reportes?' + params.toString();
        }

        // --- Vista 1: la semana, en grilla ---
        function inicioDeSemana(fecha) {
            // Lunes de la semana de `fecha` (en hora argentina). Ancla al
            // mediodía LOCAL del navegador antes de sumar/restar días enteros,
            // para no pisarse con cambios de huso horario al hacer setDate().
            const diaStr = diaArgentina(fecha.toISOString());
            const d = new Date(diaStr + 'T12:00:00');
            const diaSemana = d.getDay(); // 0 = domingo
            d.setDate(d.getDate() - (diaSemana === 0 ? 6 : diaSemana - 1));
            return d;
        }
        let semanaInicioCron = inicioDeSemana(new Date());
        let tipoFiltroCron = 'todo';
        const DIAS_SEMANA_CORTOS = ['Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb', 'Dom'];
        const FRANJAS_CRON = [['manana', '🌅'], ['tarde', '🌞'], ['noche', '🌙']];

        // Nombres cortos fijos para la columna angosta de la grilla (recortar
        // el nombre completo con "…" dejaba escuelas indistinguibles, ej. "EP
        // N°23 (Los Ta…" y "EP N°20 / ES N°…"). Clave = "planilla" (el mismo
        // valor del <select> del formulario, ver planillaAId/idAPlanilla).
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

        function iconoDeReporte(r) {
            const el = document.createElement('span');
            el.className = 'cron-icono-reporte';
            const spanEmoji = document.createElement('span');
            if (r.tipo === 'cielo' && r.cielo) {
                const octas = r.cielo.octas;
                spanEmoji.textContent = octas <= 2 ? '☀️' : octas <= 5 ? '⛅' : '☁️';
            } else {
                spanEmoji.textContent = ICONO_TIPO_CRON[r.tipo] || '📝';
            }
            el.appendChild(spanEmoji);
            if (r.tipo === 'cielo' && r.cielo && r.cielo.extras.indexOf('truenos') !== -1) {
                const spanRayo = document.createElement('span');
                spanRayo.textContent = '⛈️';
                el.appendChild(spanRayo);
            }
            if (r.tipo === 'lluvia' && r.lluvia_mm != null) {
                const mm = document.createElement('span');
                mm.className = 'cron-mm';
                mm.textContent = r.lluvia_mm + 'mm';
                el.appendChild(mm);
            }
            el.addEventListener('click', function() { abrirDetalleReporte(r); });
            return el;
        }

        function pintarGrillaSemana(reportes, desde) {
            const grilla = document.getElementById('cron-grilla');
            grilla.innerHTML = '';

            const nombresPorClave = new Map();
            reportes.forEach(function(r) {
                const clave = r.escuela || 'otros';
                if (!nombresPorClave.has(clave)) nombresPorClave.set(clave, r.escuela_nombre || 'Otros lugares');
            });
            const claves = Array.from(nombresPorClave.keys()).sort(function(a, b) {
                if (a === 'otros') return 1;
                if (b === 'otros') return -1;
                return nombresPorClave.get(a).localeCompare(nombresPorClave.get(b));
            });

            // Cabecera en 2 filas: arriba el día (una celda que abarca sus 3
            // franjas), abajo 🌅/☀️/🌙. La celda vacía de la esquina abarca
            // las 2 filas de cabecera, para que la columna de escuelas
            // arranque recién en la fila 3.
            const cabeceraVacia = document.createElement('div');
            cabeceraVacia.className = 'cron-celda cron-cabecera cron-celda-escuela';
            cabeceraVacia.style.gridRow = 'span 2';
            grilla.appendChild(cabeceraVacia);
            for (let d = 0; d < 7; d++) {
                const fecha = new Date(desde); fecha.setDate(fecha.getDate() + d);
                const cabDia = document.createElement('div');
                cabDia.className = 'cron-celda cron-cabecera-dia';
                cabDia.style.gridColumn = 'span 3';
                cabDia.textContent = DIAS_SEMANA_CORTOS[d] + ' ' + fecha.getDate();
                grilla.appendChild(cabDia);
            }
            for (let d = 0; d < 7; d++) {
                FRANJAS_CRON.forEach(function(franja) {
                    const cab = document.createElement('div');
                    cab.className = 'cron-celda cron-cabecera';
                    cab.textContent = franja[1];
                    grilla.appendChild(cab);
                });
            }

            if (!claves.length) {
                const vacio = document.createElement('div');
                vacio.style.gridColumn = '1 / -1';
                vacio.className = 'text-center text-sm font-bold text-slate-400 py-8';
                vacio.textContent = 'No hay reportes esta semana.';
                grilla.appendChild(vacio);
                return;
            }

            claves.forEach(function(clave) {
                const nombreCompleto = nombresPorClave.get(clave);
                const nombreFila = document.createElement('div');
                nombreFila.className = 'cron-celda cron-celda-escuela';
                nombreFila.textContent = nombreCortoEscuela(clave, nombreCompleto);
                nombreFila.title = nombreCompleto;
                grilla.appendChild(nombreFila);

                for (let d = 0; d < 7; d++) {
                    const fecha = new Date(desde); fecha.setDate(fecha.getDate() + d);
                    const diaStr = aYYYYMMDD(fecha);
                    FRANJAS_CRON.forEach(function(franja) {
                        const celda = document.createElement('div');
                        celda.className = 'cron-celda';
                        reportes.filter(function(r) {
                            return (r.escuela || 'otros') === clave && diaArgentina(r.ts) === diaStr && franjaDelDia(r.ts) === franja[0];
                        }).forEach(function(r) { celda.appendChild(iconoDeReporte(r)); });
                        grilla.appendChild(celda);
                    });
                }
            });
        }

        function cargarYPintarSemana() {
            const estado = document.getElementById('cron-semana-estado');
            estado.classList.remove('hidden');
            estado.textContent = 'Cargando...';

            const desde = semanaInicioCron;
            const hasta = new Date(desde); hasta.setDate(hasta.getDate() + 6);
            document.getElementById('cron-rango-semana').textContent =
                'Semana del ' + desde.toLocaleDateString('es-AR', { day: 'numeric', month: 'long' }) +
                ' al ' + hasta.toLocaleDateString('es-AR', { day: 'numeric', month: 'long' });

            const url = urlReportesPeriodo({
                desde: aYYYYMMDD(desde), hasta: aYYYYMMDD(hasta),
                tipo: tipoFiltroCron === 'todo' ? null : tipoFiltroCron
            });
            fetch(url).then(function(r) { return r.json(); }).then(function(reportes) {
                pintarGrillaSemana(reportes, desde);
                estado.classList.add('hidden');
            }).catch(function(err) {
                console.error('No se pudieron cargar los reportes de la semana', err);
                estado.textContent = 'No se pudo conectar con el servidor.';
            });
        }

        function actualizarBotonesTipoCron() {
            document.querySelectorAll('.cron-chip-tipo').forEach(function(chip) {
                const activo = chip.dataset.tipoCron === tipoFiltroCron;
                chip.className = 'cron-chip-tipo px-4 py-2 rounded-xl font-black text-xs border-2 transition ' +
                    (activo ? 'bg-violet-600 text-white border-violet-600' : 'bg-white text-slate-500 border-slate-200 hover:border-violet-300');
            });
        }
        document.querySelectorAll('.cron-chip-tipo').forEach(function(chip) {
            chip.addEventListener('click', function() {
                tipoFiltroCron = chip.dataset.tipoCron;
                actualizarBotonesTipoCron();
                cargarYPintarSemana();
            });
        });
        document.getElementById('btn-semana-anterior').addEventListener('click', function() {
            semanaInicioCron.setDate(semanaInicioCron.getDate() - 7);
            cargarYPintarSemana();
        });
        document.getElementById('btn-semana-siguiente').addEventListener('click', function() {
            semanaInicioCron.setDate(semanaInicioCron.getDate() + 7);
            cargarYPintarSemana();
        });

        // --- Detalle de un reporte individual (clic en un ícono de la grilla) ---
        function abrirDetalleReporte(r) {
            const titulo = document.getElementById('cron-detalle-titulo');
            const cuerpo = document.getElementById('cron-detalle-cuerpo');
            titulo.textContent = (TIPO_INFO[r.tipo] || TIPO_INFO.otro).label;
            cuerpo.innerHTML = '';

            const linea1 = document.createElement('p');
            linea1.className = 'font-black text-slate-700';
            linea1.textContent = (r.escuela_nombre || 'Otro lugar') + ' · ' + horaArgentina(r.ts) + ' hs';
            cuerpo.appendChild(linea1);

            if (r.tipo === 'cielo' && r.cielo) {
                const dibujo = document.createElement('div');
                dibujo.innerHTML = dibujarCieloSVG(r); // SVG armado por nosotros
                cuerpo.appendChild(dibujo);
                const nombresNubes = r.cielo.nubes.map(function(slug) {
                    const n = NUBES.find(function(x) { return x.slug === slug; });
                    return n ? n.emoji + ' ' + n.facil : slug;
                }).join(', ');
                if (nombresNubes) {
                    const pNubes = document.createElement('p');
                    pNubes.className = 'text-sm font-bold text-slate-600';
                    pNubes.textContent = nombresNubes;
                    cuerpo.appendChild(pNubes);
                }
                const SOL_INFO = { si: '☀️ Se veía el sol (o la luna)', parcial: '🌤️ Se veía a medias', no: '☁️ No se veía el sol' };
                const EXTRA_INFO = { lluvia: '🌧️ Lluvia', truenos: '⚡ Truenos', niebla: '🌫️ Niebla', viento: '🌬️ Viento' };
                if (r.cielo.sol && SOL_INFO[r.cielo.sol]) {
                    const pSol = document.createElement('p');
                    pSol.className = 'text-sm font-semibold text-slate-600';
                    pSol.textContent = SOL_INFO[r.cielo.sol];
                    cuerpo.appendChild(pSol);
                }
                if (r.cielo.extras && r.cielo.extras.length) {
                    const pExtras = document.createElement('p');
                    pExtras.className = 'text-sm font-semibold text-slate-600';
                    pExtras.textContent = r.cielo.extras.map(function(e) { return EXTRA_INFO[e] || e; }).join(' · ');
                    cuerpo.appendChild(pExtras);
                }
                const seccionSatelite = domSeccionSatelite(r);
                if (seccionSatelite) cuerpo.appendChild(seccionSatelite);
            }
            if (r.resumen) {
                const pResumen = document.createElement('p');
                pResumen.className = 'text-sm font-semibold text-slate-600';
                pResumen.textContent = r.resumen;
                cuerpo.appendChild(pResumen);
            }
            if (r.foto_url) {
                const img = document.createElement('img');
                img.src = SERVIDOR_URL + r.foto_url;
                img.className = 'w-full rounded-2xl border-2 border-slate-100';
                img.alt = '';
                cuerpo.appendChild(img);
            }
            document.getElementById('cron-detalle-overlay').classList.remove('hidden');
            document.getElementById('cron-detalle-overlay').classList.add('flex');
        }
        function cerrarDetalleCron() {
            document.getElementById('cron-detalle-overlay').classList.add('hidden');
            document.getElementById('cron-detalle-overlay').classList.remove('flex');
        }
        document.getElementById('btn-cerrar-cron-detalle').addEventListener('click', cerrarDetalleCron);
        document.getElementById('cron-detalle-overlay').addEventListener('click', function(e) {
            if (e.target.id === 'cron-detalle-overlay') cerrarDetalleCron();
        });

        // --- Vista 2: por evento ---
        const VENTANA_EVENTO_CRON_MS = 18 * 60 * 60 * 1000;
        function agruparEventosCron(reportes) {
            const eventos = [];
            TIPOS_EVENTO_CRON.forEach(function(tipo) {
                const delTipo = reportes.filter(function(r) { return r.tipo === tipo; })
                    .sort(function(a, b) { return new Date(a.ts) - new Date(b.ts); });
                let actual = null;
                delTipo.forEach(function(r) {
                    if (actual && new Date(r.ts) - new Date(actual.reportes[actual.reportes.length - 1].ts) <= VENTANA_EVENTO_CRON_MS) {
                        actual.reportes.push(r);
                    } else {
                        actual = { tipo: tipo, reportes: [r] };
                        eventos.push(actual);
                    }
                });
            });
            eventos.forEach(function(ev) {
                ev.escuelas = Array.from(new Set(ev.reportes.map(function(r) { return r.escuela || 'otros'; })));
                ev.inicio = ev.reportes[0].ts;
                ev.fin = ev.reportes[ev.reportes.length - 1].ts;
                ev.id = 'evento-' + ev.tipo + '-' + diaArgentina(ev.inicio);
            });
            eventos.sort(function(a, b) { return new Date(b.fin) - new Date(a.fin); });
            return eventos;
        }

        function etiquetaEventoCron(ev) {
            const inicioD = new Date(ev.inicio), finD = new Date(ev.fin);
            const mismoDia = diaArgentina(ev.inicio) === diaArgentina(ev.fin);
            const opcionesLargas = { day: 'numeric', month: 'long', timeZone: 'America/Argentina/Buenos_Aires' };
            let fechaTexto;
            if (mismoDia) {
                fechaTexto = inicioD.toLocaleDateString('es-AR', opcionesLargas);
            } else {
                fechaTexto = inicioD.toLocaleDateString('es-AR', { day: 'numeric', timeZone: 'America/Argentina/Buenos_Aires' }) +
                    ' al ' + finD.toLocaleDateString('es-AR', opcionesLargas);
            }
            const etiquetaTipo = (TIPO_INFO[ev.tipo] || TIPO_INFO.otro).label.replace(/^\S+\s*/, '');
            return (ICONO_TIPO_CRON[ev.tipo] || '📝') + ' ' + etiquetaTipo + ' · ' + fechaTexto +
                ' · ' + ev.escuelas.length + ' escuela' + (ev.escuelas.length === 1 ? '' : 's') +
                ' · ' + ev.reportes.length + ' reporte' + (ev.reportes.length === 1 ? '' : 's');
        }

        function pintarMapaEventoCron(idMapa, ev) {
            const puntos = [];
            const vistos = new Set();
            const mapa = L.map(idMapa, { scrollWheelZoom: false, zoomControl: false }).setView([-35.1, -57.65], 8);
            capaArgenmap().addTo(mapa);
            ev.reportes.forEach(function(r) {
                const clave = r.escuela || 'otros';
                if (vistos.has(clave) || r.lat == null) return;
                vistos.add(clave);
                const m = L.circleMarker([r.lat, r.lon], { radius: 7, color: '#fff', weight: 2, fillColor: '#8b5cf6', fillOpacity: 0.9 }).addTo(mapa);
                const etiqueta = document.createElement('span');
                etiqueta.textContent = r.escuela_nombre || 'Otro lugar';
                m.bindTooltip(etiqueta, { direction: 'top' });
                puntos.push([r.lat, r.lon]);
            });
            if (puntos.length) mapa.fitBounds(puntos, { padding: [20, 20], maxZoom: 12 });
        }

        function armarDetalleEventoCron(cont, ev) {
            const explicacion = EXPLICACION_EVENTO_CRON[ev.tipo];
            if (explicacion) {
                const caja = document.createElement('div');
                caja.className = 'bg-amber-50 border-2 border-amber-200 rounded-2xl p-3 mb-3';
                const tituloCaja = document.createElement('p');
                tituloCaja.className = 'font-black text-amber-800 text-xs mb-1';
                tituloCaja.textContent = '¿Por qué pasa?';
                caja.appendChild(tituloCaja);
                const texto = document.createElement('p');
                texto.className = 'text-xs font-semibold text-amber-700';
                texto.textContent = explicacion;
                caja.appendChild(texto);
                cont.appendChild(caja);
            }

            // Mini línea de horas: cuándo reportó por primera vez cada escuela.
            const primeraPorEscuela = new Map();
            ev.reportes.forEach(function(r) {
                const clave = r.escuela || 'otros';
                if (!primeraPorEscuela.has(clave) || new Date(r.ts) < new Date(primeraPorEscuela.get(clave).ts)) {
                    primeraPorEscuela.set(clave, r);
                }
            });
            const ordenadas = Array.from(primeraPorEscuela.values()).sort(function(a, b) { return new Date(a.ts) - new Date(b.ts); });
            const lineaHoras = document.createElement('div');
            lineaHoras.className = 'space-y-1 mb-3';
            ordenadas.forEach(function(r) {
                const fila = document.createElement('div');
                fila.className = 'flex items-center gap-2 text-xs';
                const hora = document.createElement('span');
                hora.className = 'font-black text-violet-600 w-12 shrink-0';
                hora.textContent = horaArgentina(r.ts);
                const nombre = document.createElement('span');
                nombre.className = 'font-bold text-slate-600';
                nombre.textContent = r.escuela_nombre || 'Otro lugar';
                fila.appendChild(hora);
                fila.appendChild(nombre);
                lineaHoras.appendChild(fila);
            });
            cont.appendChild(lineaHoras);

            if (ev.tipo === 'lluvia') {
                const mmPorEscuela = new Map();
                ev.reportes.forEach(function(r) {
                    const clave = r.escuela || 'otros';
                    const prev = mmPorEscuela.get(clave) || { nombre: r.escuela_nombre || 'Otro lugar', mm: 0 };
                    prev.mm += (r.lluvia_mm || 0);
                    mmPorEscuela.set(clave, prev);
                });
                const filas = Array.from(mmPorEscuela.values()).sort(function(a, b) { return b.mm - a.mm; });
                const maximo = Math.max.apply(null, filas.map(function(f) { return f.mm; })) || 1;
                const barras = document.createElement('div');
                barras.className = 'space-y-1.5 mb-3';
                filas.forEach(function(f) {
                    const fila = document.createElement('div');
                    fila.className = 'flex items-center gap-2';
                    const nombre = document.createElement('span');
                    nombre.className = 'text-[10px] font-bold text-slate-500 w-20 shrink-0 truncate';
                    nombre.textContent = f.nombre;
                    const pista = document.createElement('div');
                    pista.className = 'flex-1 bg-blue-50 rounded-full h-4 overflow-hidden';
                    const barra = document.createElement('div');
                    barra.className = 'bg-blue-500 h-full rounded-full flex items-center justify-end pr-1';
                    barra.style.width = Math.max(8, (f.mm / maximo) * 100) + '%';
                    const mmTxt = document.createElement('span');
                    mmTxt.className = 'text-[9px] font-black text-white';
                    mmTxt.textContent = f.mm.toFixed(1) + 'mm';
                    barra.appendChild(mmTxt);
                    pista.appendChild(barra);
                    fila.appendChild(nombre);
                    fila.appendChild(pista);
                    barras.appendChild(fila);
                });
                cont.appendChild(barras);
            }

            const idMapa = 'mapa-evento-' + ev.id;
            const divMapa = document.createElement('div');
            divMapa.id = idMapa;
            divMapa.className = 'w-full h-40 rounded-xl border-2 border-slate-100 overflow-hidden';
            cont.appendChild(divMapa);
            setTimeout(function() { pintarMapaEventoCron(idMapa, ev); }, 0);
        }

        function pintarEventosCron(eventos) {
            const lista = document.getElementById('cron-eventos-lista');
            lista.innerHTML = '';
            if (!eventos.length) {
                const vacio = document.createElement('p');
                vacio.className = 'text-center text-sm font-bold text-slate-400 py-8';
                vacio.textContent = 'Todavía no hay eventos para mostrar.';
                lista.appendChild(vacio);
                return;
            }
            eventos.forEach(function(ev) {
                const tarjeta = document.createElement('div');
                tarjeta.id = ev.id;
                tarjeta.className = 'cron-evento-tarjeta bg-white rounded-[1.5rem] border-4 border-slate-100 shadow-md p-4 mb-5 cursor-pointer hover:border-violet-200 transition';

                const tituloTarjeta = document.createElement('p');
                tituloTarjeta.className = 'font-black text-slate-800';
                tituloTarjeta.textContent = etiquetaEventoCron(ev);
                tarjeta.appendChild(tituloTarjeta);

                const linkChico = document.createElement('a');
                linkChico.href = '#' + ev.id;
                linkChico.className = 'text-[10px] font-bold text-violet-400';
                linkChico.textContent = 'Enlace a este evento';
                linkChico.addEventListener('click', function(e) { e.stopPropagation(); });
                tarjeta.appendChild(linkChico);

                const detalle = document.createElement('div');
                detalle.className = 'mt-3 hidden';
                tarjeta.appendChild(detalle);

                tarjeta.addEventListener('click', function() {
                    const estabaAbierto = !detalle.classList.contains('hidden');
                    detalle.classList.toggle('hidden', estabaAbierto);
                    if (!estabaAbierto && !detalle.dataset.armado) {
                        armarDetalleEventoCron(detalle, ev);
                        detalle.dataset.armado = '1';
                    }
                });
                lista.appendChild(tarjeta);
            });
        }

        let eventosCronCargados = false;
        function cargarYPintarEventosCron() {
            const estado = document.getElementById('cron-eventos-estado');
            estado.classList.remove('hidden');
            estado.textContent = 'Cargando...';
            fetch(urlReportesPeriodo({ dias: 30 })).then(function(r) { return r.json(); }).then(function(reportes) {
                eventosCronCargados = true;
                pintarEventosCron(agruparEventosCron(reportes));
                estado.classList.add('hidden');
            }).catch(function(err) {
                console.error('No se pudieron cargar los eventos', err);
                estado.textContent = 'No se pudo conectar con el servidor.';
            });
        }

        function mostrarVistaCron(vista) {
            document.getElementById('cron-vista-semana').classList.toggle('hidden', vista !== 'semana');
            document.getElementById('cron-vista-eventos').classList.toggle('hidden', vista !== 'eventos');
            const activo = 'bg-violet-600 text-white border-violet-600';
            const inactivo = 'bg-white text-slate-500 border-slate-200 hover:border-violet-300';
            document.getElementById('btn-cron-semana').className = 'px-5 py-2.5 rounded-xl font-black text-sm border-2 transition ' + (vista === 'semana' ? activo : inactivo);
            document.getElementById('btn-cron-eventos').className = 'px-5 py-2.5 rounded-xl font-black text-sm border-2 transition ' + (vista === 'eventos' ? activo : inactivo);
            if (vista === 'eventos' && !eventosCronCargados) cargarYPintarEventosCron();
        }
        document.getElementById('btn-cron-semana').addEventListener('click', function() { mostrarVistaCron('semana'); });
        document.getElementById('btn-cron-eventos').addEventListener('click', function() { mostrarVistaCron('eventos'); });

        // Enlace compartible de un evento: #evento-<tipo>-<AAAA-MM-DD de inicio>.
        // Pide ese período puntual con desde/hasta (con un día de margen de cada
        // lado) en vez de depender de que ya esté cargada "la semana" de hoy.
        function manejarHashEventoCron() {
            const m = location.hash.replace('#', '').match(/^(evento-[a-z]+-\d{4}-\d{2}-\d{2})$/);
            if (!m) return;
            const id = m[1];
            const fecha = id.slice(-10);
            const tipo = id.slice('evento-'.length, id.length - 11);
            // Evita que mostrarVistaCron dispare además la carga general de
            // "últimos 30 días" (pisaría, en una carrera, el render puntual
            // de este evento de más abajo).
            eventosCronCargados = true;
            mostrarVistaCron('eventos');
            const centro = new Date(fecha + 'T12:00:00');
            const desde = new Date(centro); desde.setDate(desde.getDate() - 1);
            const hasta = new Date(centro); hasta.setDate(hasta.getDate() + 2);
            const estado = document.getElementById('cron-eventos-estado');
            estado.classList.remove('hidden');
            estado.textContent = 'Cargando el evento...';
            fetch(urlReportesPeriodo({ desde: aYYYYMMDD(desde), hasta: aYYYYMMDD(hasta), tipo: tipo }))
                .then(function(r) { return r.json(); })
                .then(function(reportes) {
                    eventosCronCargados = true;
                    pintarEventosCron(agruparEventosCron(reportes));
                    estado.classList.add('hidden');
                    const el = document.getElementById(id);
                    if (el) {
                        el.scrollIntoView({ behavior: PREFIERE_MENOS_MOVIMIENTO ? 'auto' : 'smooth', block: 'center' });
                        el.click();
                    }
                })
                .catch(function() { estado.textContent = 'No se pudo cargar el evento.'; });
        }

