// A static site is an app whose restart command is deployd's own index.html check.
export function isStaticSite(spec) {
  const restart = spec?.restart?.command || []
  return restart.length === 3 && restart[0] === '/usr/bin/test' && restart[1] === '-s'
    && restart[2] === `${spec.current_link}/index.html`
}
