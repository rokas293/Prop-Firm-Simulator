// propbt CI on Jenkins. Mirrors .github/workflows/ci.yml (which stays the merge gate); see jenkins/README.md.
// Library: vars/pythonTests.groovy, registered as "propbt-lib" by jenkins/casc.yaml.
@Library('propbt-lib') _

// DECLARATIVE vs SCRIPTED pipeline syntax
//   Declarative (this file: `pipeline { ... }`) has a fixed shape (agent, options, stages, post). Jenkins validates it
//   before running anything, shows each stage in the UI, and can restart from a stage. Only a restricted subset of
//   Groovy is allowed in it, which keeps pipelines readable and uniform.
//   Scripted (`node { ... }`, or a `script { ... }` block inside a declarative stage) is plain Groovy: loops, variables,
//   try/catch/finally, maps. It can express anything, with no structure checked for you and more ways to get lost.
//   Rule of thumb used here: declarative for the skeleton, a `script {}` block only where real logic is needed
//   (the "Build images" stage below loops over the images).

pipeline {
    // The one permanent agent (jenkins/casc.yaml, jenkins/agent.Dockerfile). The controller has no executors.
    agent { label 'propbt' }

    options {
        timeout(time: 60, unit: 'MINUTES')                              // three suites in parallel on 2 cores are slow
        buildDiscarder(logRotator(numToKeepStr: '10', artifactNumToKeepStr: '3'))
        timestamps()
        disableConcurrentBuilds()                                       // one 2-core box; two builds would only fight
    }

    environment {
        CI = 'true'
        UV_NO_PROGRESS = '1'
        IMAGE_TAG = "jenkins-${BUILD_NUMBER}"                           // per-build tags, so cleanup removes exactly ours
    }

    stages {
        stage('Checkout') {
            steps {
                checkout scm
                // PROPBT_ALLOW_SKIPS=1 would turn a skipped test into a pass (conftest.py). It must never be set here.
                sh 'test -z "${PROPBT_ALLOW_SKIPS:-}"'
            }
        }

        stage('Install') {
            steps {
                // One sync for every parallel branch below, which then run with --no-sync.
                sh 'uv sync --frozen --extra dev --extra viz --extra research'
                dir('app/frontend') {
                    sh 'npm ci --no-audit --no-fund'
                }
                script {
                    // The version has one home: pyproject.toml. The SHA is the commit this build checked out.
                    env.APP_VERSION = sh(returnStdout: true, script:
                        '''uv run --frozen --no-sync python -c "import tomllib; print(tomllib.load(open('pyproject.toml', 'rb'))['project']['version'])"''').trim()
                    env.GIT_SHA = sh(returnStdout: true, script: 'git rev-parse HEAD').trim()
                }
            }
        }

        stage('Ruff') {
            steps {
                sh 'uv run --frozen --no-sync ruff check .'
            }
        }

        stage('Mypy') {
            steps {
                sh 'uv run --frozen --no-sync python scripts/mypy_baseline.py'
            }
        }

        stage('Tests') {
            parallel {
                stage('Python (no market data)') {
                    steps {
                        pythonTests(name: 'engine', marker: 'not needs_data', emptyData: true)
                        pythonTests(name: 'backend', paths: ['app/backend/tests'], marker: 'not needs_data', emptyData: true)
                    }
                }
                stage('Synthetic market tests') {
                    // The needs_data tests that pass unchanged on the generated market (tests/synthetic/classification.json).
                    steps {
                        pythonTests(name: 'engine-synthetic', marker: 'needs_data',
                                    extraArgs: ['-p', 'tests.synthetic.plugin', '--synthetic-market'])
                        pythonTests(name: 'backend-synthetic', paths: ['app/backend/tests'], marker: 'needs_data',
                                    extraArgs: ['-p', 'tests.synthetic.plugin', '--synthetic-market'])
                    }
                }
                stage('Frontend (eslint + vitest + build)') {
                    steps {
                        dir('app/frontend') {
                            catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') { sh 'npm run lint' }
                            catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') { sh 'npm test' }
                            catchError(buildResult: 'FAILURE', stageResult: 'FAILURE') { sh 'npm run build' }
                        }
                    }
                }
            }
        }

        stage('Build images') {
            steps {
                // SCRIPTED syntax, on purpose: a loop over the images with a try/catch, which declarative cannot express.
                // (keySet().toList(): a Groovy iterator cannot be saved when a pipeline step runs inside the loop.)
                script {
                    def images = [backend: 'docker/backend.Dockerfile', frontend: 'docker/frontend.Dockerfile']
                    def names = images.keySet().toList()
                    try {
                        for (name in names) {
                            sh "docker build -f ${images[name]} -t propbt-${name}:${env.IMAGE_TAG} " +
                               "--build-arg APP_VERSION=${env.APP_VERSION} --build-arg GIT_SHA=${env.GIT_SHA} ."
                        }
                    } catch (err) {
                        sh 'docker image ls --filter "reference=propbt-*" || true'
                        throw err
                    }
                }
            }
        }

        stage('Data-leak guard and layer scan') {
            steps {
                sh 'uv run --frozen --no-sync python scripts/check_no_market_data.py'
                // Every layer of both images, not just the final filesystem. The tars are deleted at once (15 GB disk).
                sh '''
                    docker save "propbt-backend:${IMAGE_TAG}" -o backend.tar
                    docker save "propbt-frontend:${IMAGE_TAG}" -o frontend.tar
                    rc=0
                    uv run --frozen --no-sync python scripts/check_image_no_data.py backend.tar frontend.tar || rc=$?
                    rm -f backend.tar frontend.tar
                    exit $rc
                '''
            }
        }

        stage('Image size budget') {
            steps {
                sh 'bash scripts/check_image_size.sh "propbt-backend:${IMAGE_TAG}" 600'
            }
        }
    }

    post {
        always {
            junit testResults: 'junit/*.xml', allowEmptyResults: true
            archiveArtifacts artifacts: 'junit/*.xml, app/frontend/dist/**', allowEmptyArchive: true
            // 15 GB disk: remove this build's image tags and anything dangling, trim the build cache, then the workspace.
            sh '''
                docker image rm -f "propbt-backend:${IMAGE_TAG}" "propbt-frontend:${IMAGE_TAG}" || true
                docker image prune -f || true
                docker builder prune -f --keep-storage 3GB || true
                docker system df || true
            '''
            deleteDir()
        }
    }
}
