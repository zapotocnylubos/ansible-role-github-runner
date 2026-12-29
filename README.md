# Ansible role: github_runner

[![CI](https://github.com/zapotocnylubos/ansible-role-github-runner/actions/workflows/ci.yml/badge.svg)](https://github.com/zapotocnylubos/ansible-role-github-runner/actions/workflows/ci.yml)

GitHub Actions jobs on your own server: a fresh runner for every job, several at once, and none when there is nothing to
do. For an organization or a single repository.

It is GitHub's own [Actions Runner Controller](https://github.com/actions/actions-runner-controller) on
[k3s](https://k3s.io), a small Kubernetes, on one machine. You need to know neither to use it.

## What you get

- **One line in a workflow:** `runs-on: my-runners`. The rest of the workflow stays as it was.
- **A clean runner for every job,** thrown away after it, so no job finds what another left. As many run at once as the
  machine fits, up to your limit.
- **Docker in every job:** `docker run`, `services:`, `container:` and image builds work.
- **Images pulled once:** what Docker in a job runs or pulls from Docker Hub and ghcr.io, when public, comes through
  mirrors on the machine, which keep it for 7 days. Nothing changes in the workflow, and Docker goes to the registry
  itself when a mirror is down.
- **A build cache the jobs share,** for the jobs that [ask for it](#recipes).
- **Wrong credentials are found at once:** the run ends only when GitHub took the App's key and the runner group and the
  runners listen for jobs, or fails with GitHub's answer.
- **Jobs survive your changes:** they go on while k3s restarts, and when the runners must be replaced, the running jobs
  finish first and queued ones wait at GitHub.
- **Nothing reached from outside:** the machine only connects out to GitHub.
- Pinned versions, downloads checked against their release's checksums, updated by Renovate. Safe to run again; check
  mode changes nothing.

## Requirements

- **A machine of its own,** Debian 12 or 13 or Ubuntu 24.04, amd64 or arm64, that runs nothing else of value:
  [a job can become root on it](#good-to-know). From 4 CPUs, 8 GB of memory and 60 GB of disk; each runner asks for
  1 CPU and 2 GB, and the shared BuildKit for as much.
- **A firewall** that closes ports 6443, 10250 and 8472 from outside, and lets the cluster's own containers through, such as
  [`zapotocnylubos.baseline`](https://github.com/zapotocnylubos/ansible-role-baseline) (see [Recipes](#recipes)). k3s
  listens on every address.
- **A GitHub App,** made in [Quick start](#quick-start).

## Install

```yaml
# requirements.yml
roles:
  - name: zapotocnylubos.github_runner
    src: git+https://github.com/zapotocnylubos/ansible-role-github-runner.git
    version: v1.0.0
```

## Quick start

1. Make a GitHub App: in the organization's settings, *Developer settings*, *GitHub Apps*, *New GitHub App*. Turn its
   webhook off. For an organization it needs *Organization permissions*, *Self-hosted runners*: *Read and write*. For a
   single repository instead *Repository permissions*, *Administration*: *Read and write*.
2. Note its App ID, generate a private key, and put the downloaded file in your vault.
3. Install it on the organization. The number at the end of the page's address is the installation ID.

```yaml
# host_vars/ci.yml
github_runner_url: https://github.com/acme
github_runner_name: my-runners
github_runner_app_id: 123456
github_runner_installation_id: 12345678
github_runner_private_key: "{{ vault_github_runner_private_key }}"
```

```yaml
# playbook.yml
- name: CI
  hosts: ci
  become: true
  roles:
    - zapotocnylubos.github_runner
```

Then in a workflow:

```yaml
jobs:
  test:
    runs-on: my-runners
    steps:
      - run: docker run --rm hello-world
```

## Options

| Variable                        | Default   | What it does                                                                         |
| ------------------------------- | --------- | ------------------------------------------------------------------------------------ |
| `github_runner_url`             | required  | Whose jobs it runs: `https://github.com/<organization>` or `https://github.com/<owner>/<repository>`. |
| `github_runner_name`            | required  | What workflows write in `runs-on`.                                                   |
| `github_runner_app_id`          | required  | The GitHub App's ID or client ID.                                                    |
| `github_runner_installation_id` | required  | The number at the end of the address of its installation.                            |
| `github_runner_private_key`     | required  | Its private key, the whole PEM file.                                                 |
| `github_runner_group`           | `default` | The organization's runner group they join. It must exist.                            |
| `github_runner_min`             | `0`       | Runners kept waiting, so a job starts some seconds sooner.                           |
| `github_runner_max`             | `4`       | The most runners at once.                                                            |
| `github_runner_memory`          | `8Gi`     | The most memory a job's own steps may use, from `2Gi`. What it runs in Docker is not counted. |
| `github_runner_image`           | pinned    | The image the steps run in: GitHub's, or one of yours built on it.                   |

k3s is in `/var/lib/rancher`, Helm in `/opt/github-runner`. The namespaces are `arc-system` (the controller),
`arc-runners` (the runners) and `ci-cache` (the mirrors and BuildKit). The marker that the cluster is the role's is
`/var/lib/github-runner-role/cluster`: a k3s or kubectl without it is refused, never adopted.

## Good to know

- **Private repositories only.** On a public one, anybody's pull request could run its code on your machine. A runner
  group serves private repositories only unless you change it; leave that so.
- **A job can become root on the machine,** since Docker inside a job needs a privileged container. So keep nothing else
  on it, and give it no more of your network than it needs. Whoever can write a workflow in a repository that uses it can
  read the GitHub App's private key there: use that App for nothing else, with no permission beyond the one above.
- **The image has less in it than GitHub's own runners:** git, curl, jq, Python and Docker, and little more. A job sets
  up its tools with the `setup-*` actions or `sudo apt-get install`, or you put them in an image of your own.
- **A job that waits** in *Queued* found all runners busy, or the machine full. `sudo kubectl get pods -n arc-runners`
  shows the runners; one in `Pending` waits for CPU or memory.
- **When no job starts at all,** see whether the listener runs with `sudo kubectl get pods -n arc-system`, and why not
  with `sudo kubectl logs -n arc-system deployment/arc-gha-rs-controller`. Applying the role again says it too.
- **A new private key** is the same variables with new values. Delete the old key on GitHub after the run.
- **Another name or organization** replaces the runners: running jobs get up to an hour to finish. If they do not, the
  run fails, and everything is as it was; also when GitHub does not accept the App's key.
- **Private images** are never served by the mirrors; the job's own `docker login` works as usual.
- **Nothing here needs a backup:** lost with the machine are caches only.

## Recipes

**The firewall, with [`zapotocnylubos.baseline`](https://github.com/zapotocnylubos/ansible-role-baseline):** closed but
for SSH, with the cluster's own containers, which come in on `cni0`, let to its name server, its API and the caches:

```yaml
baseline_firewall_open:
  - {port: 53, proto: udp, from: [cni0]}
  - {port: 53, from: [cni0]}
  - {port: 443, from: [cni0]}
  - {port: 6443, from: [cni0]}
  - {port: 5000, from: [cni0]}      # the mirrors
  - {port: 1234, from: [cni0]}      # the shared BuildKit
```

Apply it before this role.

**The shared build cache:** a job that builds images on the shared BuildKit finds the layers of every earlier build:

```yaml
- uses: docker/setup-buildx-action@v4
  with:
    driver: remote
    endpoint: tcp://buildkitd.ci-cache.svc.cluster.local:1234
```

It takes at most 40% of the disk, and drops the oldest first. Any job can use what another built.

**Tools of your own in every job,** from an image anybody can pull:

```dockerfile
FROM ghcr.io/actions/actions-runner:2.339.1
RUN sudo apt-get update && sudo apt-get install -y build-essential
```

```yaml
github_runner_image: ghcr.io/acme/runner:1.0.0
```

Keep its base current: GitHub stops giving jobs to runners some weeks after a newer version is out.

## Upgrading and rolling back

- **Upgrade often.** GitHub refuses old runners, and the role's releases bring the current one.
- **A new controller** replaces the runners as a new name does: running jobs finish first, and queued ones wait.
- **A new k3s** restarts it, and jobs go on. A new BuildKit or a change of its settings fails the builds in progress on
  it; apply those when nothing builds.
- **Going back** to an earlier release works the same way, but for k3s, which does not promise to read a newer version's
  data. If it does not start, set the machine up again: nothing on it is worth keeping.
- **Taking it down:** remove the runners from GitHub first, then delete the machine:

  ```sh
  sudo KUBECONFIG=/etc/rancher/k3s/k3s.yaml /opt/github-runner/helm uninstall my-runners -n arc-runners --wait --cascade=foreground
  ```

## Development

```sh
bin/setup                   # the pinned tools in .venv, the collections, and the role the tests use
.venv/bin/yamllint .
.venv/bin/ansible-lint
.venv/bin/molecule test     # a virtual machine in a container: needs Docker and /dev/kvm
```

Molecule runs a Debian 13 virtual machine, so that Kubernetes changes no kernel but its own, behind the baseline role's
firewall. A stand-in for GitHub checks the App's signature and hands out jobs; no real GitHub is asked. The tests cover:

- the runners known to GitHub under their name, group and limit;
- a job taken by a fresh runner, in which Docker, both mirrors, `sudo` and the shared BuildKit work;
- a runner image built on GitHub's own;
- a job that goes on through a restart of k3s, and that ends before its runner is replaced under another name;
- the App's key replaced, with the old credentials gone, also together with the name;
- a run that gave up on a job that does not end, and one that was cut off: jobs are taken again after both;
- a key GitHub refuses together with a new name, which leaves the runners as they were;
- runners deleted by hand, brought back by the next run;
- the controller replaced by an older version and back;
- the caches closed to everything but the runners;
- refusals: an address without TLS, with a trailing slash or of an enterprise, a bad name, App, key, limit or memory, a
  k3s made otherwise, an App that GitHub does not let in, and a runner group it does not know;
- check mode on a fresh machine and on a converged one, and idempotence.

## License

MIT
