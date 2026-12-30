        function abrirLightbox(src) {
            mapasReportesInstancias.forEach(function(m) { m.closePopup(); });
            document.getElementById('lightbox-img').src = src;
            document.getElementById('lightbox').style.display = 'flex';
        }
        function cerrarLightbox() {
            document.getElementById('lightbox').style.display = 'none';
            document.getElementById('lightbox-img').src = '';
        }
        // Delegación: cualquier foto de reporte (tarjeta o popup del mapa) abre el lightbox al tocarla.
        // stopPropagation evita que el click "se filtre" al mapa de Leaflet que está debajo.
        document.addEventListener('click', function(e) {
            if (e.target.classList && e.target.classList.contains('reporte-foto')) {
                e.stopPropagation();
                abrirLightbox(e.target.src);
            }
        });

        // Tipos de reporte: ícono y color para el mapa y las tarjetas.
        function pintarMuro(reportes, contenedorId, mensajeVacio) {
            const contenedor = document.getElementById(contenedorId || 'muro-reportes');
            if (!reportes.length) {
                contenedor.innerHTML = '<p class="col-span-full text-center font-bold text-slate-400">' +
                    (mensajeVacio || 'Todavía no hay reportes cargados. ¡Sé el primero en mandar uno!') + '</p>';
                return;
            }
            contenedor.innerHTML = reportes.map(function(r) {
                const tipo = TIPO_INFO[r.tipo] || TIPO_INFO.otro;
                const foto = r.foto_url
                    ? '<div class="w-full h-48 bg-slate-100 rounded-2xl overflow-hidden mb-4 border-2 border-slate-200"><img src="' + urlFoto(r) + '" alt="" draggable="false" class="reporte-foto w-full h-full object-cover cursor-zoom-in"></div>'
                    : '';
                const datos = [];
                if (r.lluvia_mm !== undefined && r.lluvia_mm !== null) {
                    datos.push('<span class="font-black text-slate-800">🌧️ Lluvia:</span> ' + r.lluvia_mm + ' mm');
                }
                const bloqueDatos = datos.length
                    ? '<div class="bg-slate-50 p-4 rounded-2xl border-2 border-slate-100 mb-2">' + datos.map(function(d) { return '<p class="text-sm font-semibold text-slate-600 mb-2">' + d + '</p>'; }).join('') + '</div>'
                    : '';
                return '' +
                    '<div class="bg-white border-4 ' + tipo.border + ' rounded-[2rem] p-5 kid-card shadow-lg flex flex-col relative">' +
                        '<div class="absolute -top-4 left-1/2 transform -translate-x-1/2 w-6 h-6 rounded-full border-2 shadow-md ' + tipo.badge + '"></div>' +
                        '<div class="flex items-center gap-3 mb-4 mt-2">' +
                            '<div class="w-12 h-12 rounded-full flex items-center justify-center border-2 shrink-0 ' + tipo.badge + '">' +
                                '<i data-lucide="' + tipo.icon + '" class="w-6 h-6"></i>' +
                            '</div>' +
                            '<div>' +
                                '<h4 class="font-black text-slate-800 leading-tight">' + escaparHtml(r.escuela_nombre || tipo.label) + '</h4>' +
                                '<span class="text-xs font-bold text-slate-500 uppercase tracking-wider">' + tipo.label + '</span>' +
                            '</div>' +
                        '</div>' +
                        foto +
                        bloqueDatos +
                        '<p class="text-sm font-semibold text-slate-600 flex-grow">' + escaparHtml(r.resumen || '') + '</p>' +
                        '<p class="text-[10px] text-right font-bold text-slate-400 mt-2">Recibido: ' + formatearFecha(r.ts) + '</p>' +
                    '</div>';
            }).join('');
            lucide.createIcons();
        }

        function cargarReportes() {
            fetch(SERVIDOR_URL + '/api/comunidad/reportes?dias=30')
                .then(function(r) { return r.json(); })
                .then(function(reportes) {
                    reportes.sort(function(a, b) { return new Date(b.ts) - new Date(a.ts); });
                    const deHoy = reportes.filter(function(r) { return esDeHoy(r.ts); });
                    const anteriores = reportes.filter(function(r) { return !esDeHoy(r.ts); });

                    pintarMuro(deHoy, 'muro-reportes', 'Todavía no hay reportes de hoy. ¡Sé el primero en mandar uno!');

                    const lluviaDeHoy = deHoy.filter(function(r) { return r.tipo === 'lluvia'; });
                    const fenomenosDeHoy = deHoy.filter(function(r) { return TIPOS_OTROS_FENOMENOS.indexOf(r.tipo) !== -1; });
                    // Los dos mapas se crean mientras todavía están visibles (uno debajo
                    // del otro), para que Leaflet calcule bien su tamaño y el fitBounds
                    // inicial; recién después mostrarMapaComunidad('pp') oculta el que no
                    // corresponde. Si se creara ya oculto, Leaflet lo vería con tamaño 0.
                    mapaLluviaInstancia = pintarMapa(lluviaDeHoy, 'mapa-reportes-lluvia', true);
                    mapaFenomenosInstancia = pintarMapa(fenomenosDeHoy, 'mapa-reportes-fenomenos', false);
                    agregarEmasAlMapaLluvia(mapaLluviaInstancia);
                    mostrarMapaComunidad('pp');

                    // Reportes de cielo de los últimos 30 días, con su dibujo esquemático.
                    const cieloReciente = reportes.filter(function(r) { return r.tipo === 'cielo' && r.cielo; });
                    pintarMapaCielo(cieloReciente);

                    const btnAnteriores = document.getElementById('btn-ver-anteriores');
                    document.getElementById('btn-ver-anteriores-texto').textContent = anteriores.length
                        ? 'Ver reportes anteriores (' + anteriores.length + ')'
                        : 'No hay reportes anteriores';
                    btnAnteriores.disabled = !anteriores.length;
                    let anterioresPintados = false;
                    btnAnteriores.addEventListener('click', function() {
                        const contenedor = document.getElementById('muro-anteriores');
                        if (!anterioresPintados) {
                            pintarMuro(anteriores, 'muro-anteriores', 'No hay reportes anteriores.');
                            anterioresPintados = true;
                        }
                        contenedor.classList.toggle('hidden');
                    });
                })
                .catch(function(err) {
                    console.error('No se pudieron cargar los reportes del servidor', err);
                    document.getElementById('muro-reportes').innerHTML = '<p class="col-span-full text-center font-bold text-slate-400">No se pudo conectar con el servidor.</p>';
                });
        }

        // 🛰️ Tarjeta "¿Coincidimos con el satélite?": GET
        // /api/comunidad/satelite/resumen?dias=365 → {todos: {total, coincide,
        // mas_suelo, mas_satelite}, por_nube: {<slug>: {total, coincide, ...}}}.
        function nombreNubeCastellano(slug) {
            const n = NUBES.find(function(x) { return x.slug === slug; });
            return n ? n.emoji + ' ' + n.real : slug;
        }
        function pintarResumenSatelite(data) {
            const todos = (data && data.todos) || {};
            const total = todos.total || 0;
            const estadoEl = document.getElementById('satelite-estado');
            const detalleEl = document.getElementById('satelite-detalle');
            if (total < 10) {
                estadoEl.textContent = 'Todavía estamos juntando observaciones';
                estadoEl.classList.remove('hidden');
                detalleEl.classList.add('hidden');
                return;
            }
            estadoEl.classList.add('hidden');
            detalleEl.classList.remove('hidden');
            const porcentaje = Math.round((todos.coincide / total) * 100);
            document.getElementById('satelite-porcentaje').textContent = porcentaje + '%';

            const cont = document.getElementById('satelite-por-nube');
            cont.innerHTML = '';
            const porNube = data.por_nube || {};
            NUBES.forEach(function(n) {
                const stats = porNube[n.slug];
                if (!stats || !stats.total) return;
                const fila = document.createElement('div');
                fila.className = 'flex items-center justify-between gap-3 bg-slate-50 rounded-xl px-4 py-2';
                const nombre = document.createElement('span');
                nombre.className = 'font-bold text-slate-700 text-sm';
                nombre.textContent = nombreNubeCastellano(n.slug);
                const valor = document.createElement('span');
                valor.className = 'font-black text-indigo-600';
                valor.textContent = Math.round((stats.coincide / stats.total) * 100) + '%';
                fila.append(nombre, valor);
                cont.appendChild(fila);
            });
        }
        function cargarResumenSatelite() {
            fetch(SERVIDOR_URL + '/api/comunidad/satelite/resumen?dias=365')
                .then(function(r) { return r.json(); })
                .then(function(data) { pintarResumenSatelite(data); })
                .catch(function(err) {
                    console.error('No se pudo cargar el resumen de comparación con el satélite', err);
                    document.getElementById('satelite-estado').textContent = 'No se pudo conectar con el servidor.';
                    document.getElementById('satelite-estado').classList.remove('hidden');
                });
        }

