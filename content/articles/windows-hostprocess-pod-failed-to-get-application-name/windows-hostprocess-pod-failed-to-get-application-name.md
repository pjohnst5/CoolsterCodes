+++
title = "Windows HostProcess Pod: “failed to get application name from commandline: failed to find executable”"
hook = "The elusive `failed to get application name from commandline` error"
image = "./error.jpg"
published_at = 2022-02-19T22:03:09-06:00
tags = ["Kubernetes", "Windows", "Tutorials"]
youtube = "https://youtu.be/x0k4M0jY6YY"
+++

`Error: failed to start containerd task "hostprocesspod": failed to get application name from commandline "/usr/local/bin/app.exe": failed to find executable "/usr/local/bin/app.exe": unknown`

Here we will find out what causes this mysterious “`Failed to find application name from commandline`” error when launching a Windows HostProcess Pod

> [Source code](https://github.com/coolstercodes/Tutorials/tree/main/tutorials/windows-hostprocess-failed-to-get-application-name)

## Prepare a Windows HostProcess Kubernetes cluster

Use a Kubernetes cluster with a Windows worker node, containerd, and HostProcess
support enabled. Configure `kubectl` to use that cluster's context. Match the
Windows container base image to the node's supported Windows version.

The manifest below uses `registry.example.com` as a placeholder. Tag and push the
built image to your own registry, then replace that hostname in the manifest.

## Containerize a simple go-lang application

Next we will “containerize” a simple go-lang application

Check out the source code for file placement but essentially, you just run this `docker` command with the Dockerfile one directory above `app.go`:

```sh
docker build -t winhostprocessfailedtofindexecutable:v1.0.0 -f Dockerfile .
```

```docker
# Use golang image to build binary
FROM golang:1.17 AS builder

# Make a working directory
WORKDIR /usr/local/app

# Copy the source code into the container
COPY src/ .

# Build the app
RUN go build app.go

# Copy the app binary into the final container image
FROM mcr.microsoft.com/windows/nanoserver:1809
COPY --from=builder /usr/local/app/app.exe \
    /usr/local/bin/app.exe

ENTRYPOINT ["/usr/local/bin/app.exe"]
```

```go
package main

import (
	"fmt"
	"time"
)

func main() {
	fmt.Println("Hello from the HostProcess pod!")

	// Sleep
	time.Sleep(1 * time.Hour)
}
```

![](./dockerbuild.png)
*Containerize the simple go-lang app using Docker*

## Launch the HostProcess pod: “`failed to get application name from command line`” fixed

This error is so mysterious.

The fix is simple.

HostProcess pods are run as Windows host processes, so they inherit the same file structure as the Windows host.

That means, if in your `Dockerfile` you specified the entrypoint of the app as an absolute file path like I did i.e. `/usr/local/bin/app`.exe, then the HostProcess pod will try to find that executable on the Windows host but it can’t.

To get around this, you need to use the `%CONTAINER_SANDBOX_MOUNT_POINT%` environment variable in an `command` field in your deployment yaml like so:

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: hostprocesspod
spec:
  nodeSelector:
    kubernetes.io/os: windows
  securityContext:
    windowsOptions:
      hostProcess: true
      runAsUserName: "NT AUTHORITY\\Local service"
  hostNetwork: true
  containers:
  - name: hostprocesspod
    image: registry.example.com/winhostprocessfailedtofindexecutable:v1.0.0
    command: ["%CONTAINER_SANDBOX_MOUNT_POINT%/usr/local/bin/app.exe"]
```

Now you should be able to launch your pod seamlessly like so:

```ps1
kubectl apply -f hostprocesspod.yaml
```

![](./success.png)
*Successfully launching the HostProcess pod, you did it!*

