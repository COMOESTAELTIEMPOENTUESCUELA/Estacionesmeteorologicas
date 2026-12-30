        const ESCUELAS = [
            { n: 'EP N°23 (Magdalena)', c: [-35.0254, -57.7529] },
            { n: 'EP N°34 (Malagamba)', c: [-35.0724, -57.8656] },
            { n: 'San Vicente de Paul (La Plata)', c: [-34.9031, -57.9485] },
            { n: 'EP N°21 (Paraje Starace)', c: [-35.22795, -57.71827] },
            { n: 'EP N°24 (Roberto Payró)', c: [-35.18352, -57.65420] },
            { n: 'EP N°26 (Paraje José Vergara)', c: [-35.38250, -57.80414] },
            { n: 'EP N°27 (Paraje El Destino)', c: [-35.14141, -57.41025] },
            { n: 'EP N°2 (Monte Veloz)', c: [-35.46481, -57.28106] },
            { n: 'EP N°23 (Los Talas)', c: [-34.92712, -57.76241] },
            { n: 'EP N°10 (Julio Arditi)', c: [-35.12884, -57.64942] },
            // Mismo predio para las dos escuelas (La Hermosura)
            { n: 'EP N°20 / ES N°7 (La Hermosura)', c: [-34.95767, -57.81757] }
        ];

        // onClick (opcional) se dispara al tocar el ícono de una escuela, además
        // del popup con el nombre que siempre se muestra.
        // ─── RED DE ESTACIONES (EMAs): acumulado de lluvia de hoy ───────────────
        // Mismas estaciones/canales que en red-meteorologica.html, para mostrar
        // el acumulado de lluvia del día calendario (00 a 00) junto a los reportes.
        const ESTACIONES_EMA = [
            // EP N°23 (Bavío, EMA Violeta) sacada del mapa: el equipo se reemplazó por
            // la EMA Verde, que ahora transmite desde esa misma escuela (ver abajo).
            // { channels: [{ id: "2626952", key: "4XYH56YSV64HE17H" }, { id: "1778165", key: "OJ1JHKAPCCIQB4CB" }], rainMult: 0.68,
            //   n: "EP N°23 (Bavío)", c: [-35.0254, -57.7529], live: true },
            { source: "wunderground", wuId: "IVERNI9", wuKey: "6b6ee16ebab34fe5aee16ebab38fe57a",
              n: "Monte Veloz", c: [-35.46481, -57.28106], live: true },
            { id: "2218687", key: "TH3V4TJLRFZD3JSG", n: "San Vicente", c: [-34.9031, -57.9485], live: true },
            { id: "2823820", key: "FFI1HK80ZKDNS6V8", n: "Observatorio (Campbell)", c: [-34.908364, -57.933164], live: true },
            // El equipo de la EMA Verde se trasladó de la Facultad a la EP N°23 (Bavío).
            // Se muestra como "EP N°23": es la estación de la escuela, cambió el equipo.
            // cortarLluviaDesde: la estación estuvo caída ~9 días (hasta el 18/11) y al
            // reconectarse largó el backlog de pulsos sin enviar en varias tandas a lo
            // largo de varias horas. No se puede separar de la lluvia real de hoy, así
            // que no se cuenta nada anterior a este instante (ver red-meteorologica.html).
            { id: "2218686", key: "O85A0DJ31L8MQZ6F", isEmaVerde: true, n: "EP N°23", c: [-35.0254, -57.7529], live: true,
              cortarLluviaDesde: "2026-11-18T15:50:00" },
            // Daza sacada del mapa: la estación se dio de baja (fuera de operatividad).
            // { source: "wunderground", wuId: "ILAPLA66", wuKey: "470147c769f6493f8147c769f6693fd9",
            //   n: "Daza", c: [-34.9091, -57.9325], live: true },
            { source: "wunderground", wuId: "ILOSTA2", wuKey: "f1d7143d25a24b7197143d25a23b711d",
              n: "ES7 / EP20", c: [-34.95767209016535, -57.81756279329484], live: true },
            { source: "wunderground", wuId: "IBERIS14", wuKey: "af815b5b4b804cfd815b5b4b80dcfd07",
              n: "EP N°23 (Los Talas)", c: [-34.92712, -57.76241], live: true },
            { id: "2218689", key: "ZLNOSLZJPQM3H7SD", n: "EMA Blanca", c: [-34.9089, -57.9327], live: true }
            // Observatorio (Davis) sacada del mapa: sus lecturas de lluvia no son
            // confiables (reportaba mm sueltos sin que lloviera). fetchLluviaHoyDavis()
            // se deja en el código por si se puede reactivar más adelante.
        ];

        const SERVIDOR_URL = 'https://meteo-fcag.tail6408fd.ts.net';

        // El <select> de "¿De dónde sos?" sigue teniendo los mismos valores de
        // siempre (ej. "EP 23 Bavio"); el servidor espera un id de escuela, así
        // que armamos el mapa valor-del-select -> id a partir de GET /escuelas
        // ("planilla" es justo ese valor, para no tener que tocar el <select>).
        let planillaAId = {};
        // Inversa, para la cronología: id de escuela -> nombre corto fijo (ver
        // NOMBRE_CORTO_POR_PLANILLA), sin depender de recortar el nombre
        // completo (dos escuelas pueden empezar igual y volverse indistinguibles).
        let idAPlanilla = {};
        const EMA_POR_PLANILLA = {
            'EP 2': 'Monte Veloz',
            'San Vicente': 'San Vicente',
            'EP 23 Los Talas': 'EP N°23 (Los Talas)',
            'EP 20 / ES 7': 'ES7 / EP20',
            'EP 23 Bavio': 'EP N°23'
        };

        // Pequeño script para que cuando el vecino toque "subir foto", se muestre un cartel avisándole que la foto se cargó bien.
        // ── REPORTE DE CIELO ────────────────────────────────────────────────
        // Set de 8 nubes (nombre fácil + nombre real), una por "familia" visible
        // a simple vista: bajas, medias, altas y la de desarrollo vertical.
        // "color" y "altura" los reusa después el dibujo del cielo en el popup del mapa.
        const NUBES = [
            { slug: 'cumulus', facil: 'Algodones esponjosos', real: 'Cúmulos', emoji: '⛅', altura: 'baja', color: '#ffffff' },
            { slug: 'stratus', facil: 'Manta gris pareja', real: 'Estratos', emoji: '☁️', altura: 'baja', color: '#cbd5e1' },
            { slug: 'stratocumulus', facil: 'Techo de panqueques', real: 'Estratocúmulos', emoji: '🌥️', altura: 'baja', color: '#b6c2d1' },
            { slug: 'nimbostratus', facil: 'Manta oscura de lluvia', real: 'Nimbostratos', emoji: '🌧️', altura: 'baja', color: '#64748b' },
            { slug: 'altocumulus', facil: 'Ovejitas en fila', real: 'Altocúmulos', emoji: '🐑', altura: 'media', color: '#e2e8f0' },
            { slug: 'altostratus', facil: 'Vidrio esmerilado', real: 'Altostratos', emoji: '🌫️', altura: 'media', color: '#d6dee8' },
            { slug: 'cirrus', facil: 'Plumas finitas', real: 'Cirros', emoji: '🪶', altura: 'alta', color: '#f8fafc' },
            { slug: 'cumulonimbus', facil: 'Torre de tormenta', real: 'Cumulonimbos', emoji: '⛈️', altura: 'vertical', color: '#475569' },
        ];
        const FOTO_LADO_MAX = 1600;
        const TIPO_INFO = {
            lluvia: { label: '🌧️ Lluvia / Precipitación', icon: 'cloud-rain', border: 'border-sky-200', badge: 'bg-sky-100 text-sky-600 border-sky-300', dot: '#0ea5e9' },
            rocio: { label: '💧 Rocío', icon: 'droplet', border: 'border-blue-200', badge: 'bg-blue-100 text-blue-600 border-blue-300', dot: '#3b82f6' },
            escarcha: { label: '❄️ Escarcha / Helada', icon: 'snowflake', border: 'border-cyan-200', badge: 'bg-cyan-100 text-cyan-600 border-cyan-300', dot: '#06b6d4' },
            granizo: { label: '🧊 Granizo', icon: 'cloud-hail', border: 'border-indigo-200', badge: 'bg-indigo-100 text-indigo-600 border-indigo-300', dot: '#6366f1' },
            niebla: { label: '🌫️ Niebla', icon: 'cloud-fog', border: 'border-slate-200', badge: 'bg-slate-100 text-slate-600 border-slate-300', dot: '#94a3b8' },
            cielo: { label: '☁️ Cielo', icon: 'cloud-sun', border: 'border-indigo-200', badge: 'bg-indigo-100 text-indigo-600 border-indigo-300', dot: '#6366f1' },
            otro: { label: '📝 Otro', icon: 'message-circle', border: 'border-yellow-200', badge: 'bg-yellow-100 text-yellow-600 border-yellow-300', dot: '#64748b' },
        };

        // Tipos que van al mapa de "otros fenómenos" (todo menos lluvia)
        const TIPOS_OTROS_FENOMENOS = ['rocio', 'escarcha', 'granizo', 'niebla', 'cielo', 'otro'];

        const TIMEZONE_ARGENTINA = -3; // UTC-3, sin horario de verano

        const PREFIERE_MENOS_MOVIMIENTO = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        const CENTRO_MAPA_3D = [-57.65, -35.1]; // [lon, lat]: entre La Plata, Magdalena y Punta Indio

        // MapLibre GL JS 4 no tiene un maplibregl.supported() como el viejo
        // mapboxgl.supported(): hay que chequear WebGL a mano.
        const COLOR_DESPEJADO = '#fbbf24';
        const COLOR_PARCIAL = '#38bdf8';
        const COLOR_CUBIERTO = '#64748b';
        const COLOR_LLUVIA_3D = '#1d4ed8';
        const COLOR_TRUENOS = '#8b5cf6';
        const COLOR_SIN_DATO = '#94a3b8';

