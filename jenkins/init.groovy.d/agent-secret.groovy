// Hands the inbound agent its secret. Jenkins derives that secret from this controller's own key and the node name, so
// it cannot be chosen in casc.yaml or in the environment. It is written to a volume that only the two containers mount
// (docker-compose.yml: read-only on the agent). Runs on every start, after JCasC has created the node, so a wiped
// JENKINS_HOME (new key, new secret) takes care of itself. Never print the secret.
import java.nio.charset.StandardCharsets
import java.nio.file.Files
import java.nio.file.Paths
import java.nio.file.StandardCopyOption
import java.nio.file.attribute.PosixFilePermissions
import jenkins.model.Jenkins

def node = 'propbt-agent'
def computer = Jenkins.get().getComputer(node)
if (computer == null) {
    throw new IllegalStateException("node ${node} is missing: jenkins/casc.yaml did not create it")
}

def dir = Paths.get('/var/jenkins_agent_secret')
def tmp = Files.createTempFile(dir, 'secret', '.tmp')                  // created readable by the owner only
Files.write(tmp, computer.jnlpMac.getBytes(StandardCharsets.US_ASCII))
Files.setPosixFilePermissions(tmp, PosixFilePermissions.fromString('r--------'))
Files.move(tmp, dir.resolve('secret'), StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING)
println "agent secret for ${node} written"
