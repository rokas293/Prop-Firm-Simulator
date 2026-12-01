// Shared-library step: run one pytest selection the way .github/workflows/ci.yml does, and leave a JUnit file behind.
//
// How a global library works: Jenkins checks this repository out (jenkins/casc.yaml registers it as "propbt-lib") and
// every file under vars/ becomes a pipeline step named after the file. `pythonTests(...)` below is `call()`.
//
//   pythonTests(name: 'engine', marker: 'not needs_data', emptyData: true)
//   pythonTests(name: 'backend', paths: ['app/backend/tests'], marker: 'needs_data',
//               extraArgs: ['-p', 'tests.synthetic.plugin', '--synthetic-market'])
//
// name       JUnit file junit/<name>.xml (collected once, in the Jenkinsfile's post block)
// paths      pytest paths, default: the project's testpaths
// marker     the -m expression
// extraArgs  more pytest arguments, passed through verbatim
// emptyData  true: PROPBT_DATA_DIR is an empty directory, so a test that needs the licensed bars cannot find them
//            (the python job in ci.yml does the same). false: PROPBT_DATA_DIR stays unset.
//
// `python -m pytest`, not the `pytest` script: the synthetic plugin is imported from the repository root, which
// `python -m` puts on sys.path (ci.yml does the same). `--no-sync`: the Install stage ran `uv sync` once, and three
// parallel branches must not each rewrite the one .venv. `-p no:cacheprovider`: parallel branches share a workspace.
//
// A failing selection marks the stage and the build FAILED but does not stop the next selection, like the
// `if: ${{ !cancelled() }}` steps of ci.yml: one run reports every red suite.

def call(Map cfg = [:]) {
    String name = cfg.name ?: error('pythonTests: name is required')
    String marker = cfg.marker ?: error('pythonTests: marker is required')
    List paths = cfg.paths ?: []
    List extraArgs = cfg.extraArgs ?: []
    boolean emptyData = cfg.emptyData ?: false

    // PROPBT_ALLOW_SKIPS=1 would turn a skipped test into a pass (conftest.py). It must never be set here.
    if (env.PROPBT_ALLOW_SKIPS) {
        error('pythonTests: PROPBT_ALLOW_SKIPS is set; a skip must never turn into a pass in CI')
    }

    List args = ['python', '-m', 'pytest'] + paths + ['-m', marker] + extraArgs +
        ['-p', 'no:cacheprovider', "--junitxml=junit/${name}.xml".toString()]
    String command = 'uv run --frozen --no-sync ' + args.collect { shellQuote(it as String) }.join(' ')

    Closure run = {
        catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') {
            sh(label: "pytest ${name}", script: command)
        }
    }
    if (emptyData) {
        String dir = "${env.WORKSPACE_TMP}/empty-data-${name}".toString()
        sh "mkdir -p '${dir}'"
        withEnv(["PROPBT_DATA_DIR=${dir}"]) { run() }
    } else {
        run()
    }
}

// Single-quote for sh: a marker such as "not needs_data" has a space.
String shellQuote(String s) {
    return "'" + s.replace("'", "'\\''") + "'"
}
