// Explanatory paths only. The network ranges and replica counts come from the
// checked-in product tfvars, never a connection to an Azure subscription.
const flows = {
  entry: [
    ['identity', 'Microsoft Entra ID', 'Autenticación', 'Authentication'],
    ['shield', 'Application Gateway', 'HTTPS y WAF', 'HTTPS and WAF'],
    ['server', 'NGINX', 'Gateway privado', 'Private gateway'],
    ['container', 'Container Apps', 'Autorización en la API', 'API authorization']
  ],
  events: [
    ['database', 'Cosmos DB', 'Solicitud y evento pendiente', 'Request and pending event'],
    ['storage', 'Storage Queue', 'Entrega del mensaje', 'Message delivery'],
    ['bolt', 'Azure Functions', 'Procesamiento del evento', 'Event processing'],
    ['check', 'Cosmos DB', 'Registro de actividad', 'Activity record']
  ]
};

const details = {
  hub: {
    es: ['Red compartida', 'Un hub, dos entornos.', 'Dev y Prod se conectan al hub a través de redes distintas. Cada entorno tiene sus propios datos e identidades.'],
    en: ['Shared network', 'One hub, two environments.', 'Dev and Prod connect to the hub through separate networks. Each environment has its own data and identities.']
  },
  dev: {
    es: ['Entorno de desarrollo', 'Dev se adapta a tus pruebas.', 'La API puede bajar a cero réplicas cuando no hay tráfico. El hub sigue activo y los datos de pruebas permanecen en Dev.'],
    en: ['Development environment', 'Dev scales with your tests.', 'The API can scale down to zero replicas when idle. The hub stays online and test data stays in Dev.']
  },
  prod: {
    es: ['Entorno de producción', 'Prod mantiene capacidad de reserva.', 'La API tiene réplicas mínimas y redundancia entre zonas. Cosmos DB mantiene los datos en una única región.'],
    en: ['Production environment', 'Prod keeps capacity online.', 'The API has a replica floor and zone redundancy. Cosmos DB stores the data in a single region.']
  },
  entry: {
    es: ['Acceso a la API', 'Entrada pública, servicios privados.', 'El usuario se identifica con Entra ID. El WAF inspecciona el tráfico y la API valida el token y los permisos.'],
    en: ['API access', 'Public entry, private services.', 'Users sign in with Entra ID. The WAF inspects traffic and the API checks the token and permissions.']
  },
  events: {
    es: ['Procesamiento asíncrono', 'Una solicitud, una actividad.', 'La API guarda la solicitud y publica el evento en la cola. Si el mensaje se repite, la función reutiliza su identificador.'],
    en: ['Asynchronous processing', 'One request, one activity.', 'The API saves the request and publishes an event to the queue. On repeat delivery, the function reuses the event ID.']
  }
};

export function createExplorer(catalogue) {
  const panel = document.getElementById('topology');
  const controls = panel.querySelector('.topology-controls');
  const tabs = [...controls.querySelectorAll('button')];
  const platform = panel.querySelector('.platform-map');
  const flow = panel.querySelector('.flow-map');
  const motion = document.getElementById('map-motion');
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  let paused = false;
  let index = 0;
  let selected = 'hub';
  let language = 'es';

  function updateMotion() {
    motion.hidden = reduced.matches;
    panel.classList.toggle('paused', paused);
    motion.setAttribute('aria-label', language === 'es'
      ? (paused ? 'Reanudar animaciones' : 'Pausar animaciones')
      : (paused ? 'Resume animations' : 'Pause animations'));
  }

  function displayDetails() {
    for (const button of panel.querySelectorAll('[data-node]')) {
      button.setAttribute('aria-pressed', button.dataset.node === selected);
    }
    const [label, title, description] = details[selected][language];
    document.getElementById('topology-kicker').textContent = label;
    document.getElementById('topology-component').textContent = title;
    document.getElementById('topology-description').textContent = description;
  }

  function step([icon, title, es, en], i) {
    const row = document.createElement('div');
    row.className = 'flow-step';
    row.style.setProperty('--step', i);
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    const use = document.createElementNS(svg.namespaceURI, 'use');
    use.setAttribute('href', 'assets/icons.svg#' + icon);
    svg.setAttribute('class', 'icon');
    svg.setAttribute('aria-hidden', 'true');
    svg.append(use);
    const name = document.createElement('strong');
    const info = document.createElement('span');
    name.textContent = title;
    info.textContent = language === 'es' ? es : en;
    row.append(svg, name, info);
    return row;
  }

  function render() {
    const view = tabs[index].dataset.topology;
    panel.dataset.view = view;
    tabs.forEach((button, i) => button.setAttribute('aria-pressed', index === i));
    // Keep the full network diagram's space so changing views never moves the controls.
    platform.inert = view !== 'shared';
    flow.hidden = view === 'shared';
    if (!flow.hidden) flow.replaceChildren(...flows[view].map(step));
    displayDetails();
  }

  function choose(i) {
    index = (i + tabs.length) % tabs.length;
    selected = index === 0 ? 'hub' : tabs[index].dataset.topology;
    render();
  }

  tabs.forEach((tab, i) => tab.addEventListener('click', () => choose(i)));
  document.getElementById('map-prev').addEventListener('click', () => choose(index - 1));
  document.getElementById('map-next').addEventListener('click', () => choose(index + 1));
  motion.addEventListener('click', () => { paused = !paused; updateMotion(); });
  reduced.addEventListener('change', updateMotion);
  for (const button of platform.querySelectorAll('[data-node]')) {
    button.addEventListener('click', () => {
      selected = button.dataset.node;
      displayDetails();
    });
  }

  document.getElementById('topology-detail').addEventListener('click', () => {
    const selector = document.getElementById('diagram-select');
    const view = ['overview', 'network', 'application'][index];
    if (selector.value !== view) {
      selector.value = view;
      selector.dispatchEvent(new Event('change'));
    }
  });

  return function setLanguage(next) {
    language = next;
    const es = language === 'es';
    controls.setAttribute('aria-label', es ? 'Vista de arquitectura' : 'Architecture view');
    document.getElementById('map-prev').setAttribute('aria-label', es ? 'Vista anterior' : 'Previous view');
    document.getElementById('map-next').setAttribute('aria-label', es ? 'Vista siguiente' : 'Next view');
    for (const env of ['dev', 'prod']) {
      const { network, sample } = catalogue.presets.product.environments[env];
      document.getElementById(env + '-network').textContent = network.vnet_cidr;
      document.getElementById(env + '-capacity').textContent = 'API · ' + sample.api_min_replicas + '–' + sample.api_max_replicas + (es ? ' réplicas' : ' replicas');
    }
    updateMotion();
    render();
  };
}
