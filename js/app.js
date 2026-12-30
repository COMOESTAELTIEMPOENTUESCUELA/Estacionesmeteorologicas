        lucide.createIcons();

        // Ubicación de cada escuela de la red: se muestran siempre fijas en los
        // mapas de reportes (haya o no reportes cargados) y en el mapa del
        // formulario, para poder marcar la ubicación tocando directamente la escuela.
        // ── Menú móvil ──────────────────────────────────────────
        const menuToggle = document.getElementById('menu-toggle');
        const mobileMenu = document.getElementById('mobile-menu');
        const iconMenu   = document.getElementById('icon-menu');
        const iconClose  = document.getElementById('icon-close');

        menuToggle.addEventListener('click', () => {
            const isOpen = mobileMenu.classList.toggle('open');
            menuToggle.setAttribute('aria-expanded', isOpen);
            iconMenu.classList.toggle('hidden', isOpen);
            iconClose.classList.toggle('hidden', !isOpen);
        });

        mobileMenu.querySelectorAll('a').forEach(link => {
            link.addEventListener('click', () => {
                mobileMenu.classList.remove('open');
                menuToggle.setAttribute('aria-expanded', 'false');
                iconMenu.classList.remove('hidden');
                iconClose.classList.add('hidden');
            });
        });

        // URL del Google Apps Script (Web App) que recibe el formulario y arma la fila "Pendiente" en la Sheet.
        // Se completa cuando el coordinador despliega el script (ver scripts/apps-script-reportes.gs).
        // El servidor de la plataforma (ver servidor/docs/08-comunidad.md para el
        // "acuerdo entre la página y el servidor"). Reemplaza al Google Apps
        // Script: ahora el servidor es la fuente de verdad de los reportes.
        fetch(SERVIDOR_URL + '/api/comunidad/escuelas')
            .then(function(r) { return r.json(); })
            .then(function(lista) {
                lista.forEach(function(e) {
                    if (e.planilla) { planillaAId[e.planilla] = e.id; idAPlanilla[e.id] = e.planilla; }
                });
            })
            .catch(function(e) { console.error('No se pudo cargar la lista de escuelas del servidor', e); });

        // Solo algunas escuelas tienen EMA propia en red-meteorologica.html;
        // clave = "planilla" (ver idAPlanilla), valor = el "n" exacto de la
        // estación en esa página (para el link "Ver estación en vivo").
        try {
            iniciarMapaDeReportes3D();
        } catch (err) {
            console.error('No se pudo iniciar el mapa 3D de reportes', err);
        }

        try {
            actualizarBotonesTipoCron();
            mostrarVistaCron('semana');
            cargarYPintarSemana();
            manejarHashEventoCron();
        } catch (err) {
            console.error('No se pudo iniciar la cronología de reportes', err);
        }

        cargarReportes();
        try {
            cargarResumenSatelite();
        } catch (err) {
            console.error('No se pudo iniciar la comparación con el satélite', err);
        }
