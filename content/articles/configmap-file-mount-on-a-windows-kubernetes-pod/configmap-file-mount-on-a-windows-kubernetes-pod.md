+++
title = "ConfigMap File Mount on a Windows Kubernetes Pod"
hook = "Mounting a ConfigMap as a file in Windows Kubernetes"
image = "./terminal.jpg"
published_at = 2022-01-30T01:01:00-06:00
tags = ["Kubernetes", "Windows", "Tutorials"]
youtube = "https://youtu.be/8Sab4zv0GXg"
+++

In this article we will mount a [configMap](https://kubernetes.io/docs/concepts/configuration/configmap/) as a file into a Windows Kubernetes pod.

ConfigMaps let you specify configuration values of an application as part of the deployment yaml. This decouples your application deployment from the config values, which is best practice.

> [Source code](https://github.com/coolstercodes/Tutorials/tree/main/tutorials/configmap-file-mount-windows-kubernetes)

## Prepare a Windows Kubernetes cluster

Use a Kubernetes cluster with a Windows worker node and configure `kubectl` to
use its context. The Windows container base image must match the node's supported
Windows version.

The manifests below use `registry.example.com` as a placeholder. Tag and push the
built image to your own registry, then replace that hostname in the manifest.

## Build a containerized app

The app we create will simply print the contents of a given file.

```go
package main

import (
	"fmt"
	"io/ioutil"
	"os"
	"time"
)

func main() {
	configMapFilePath := os.Args[1]

	fmt.Printf("configMap file path: %s\n", configMapFilePath)

	// Read the configMap as a file from inside the container!
	content, err := ioutil.ReadFile(configMapFilePath)
	if err != nil {
		fmt.Printf("Error from reading: %v\n", err)
	}
	text := string(content)
	fmt.Println(text)

	// Sleep
	time.Sleep(1 * time.Hour)
}
```

We containerize it with a `Dockerfile`, which packages the executable into container format:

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

And bulid it using the `docker` command like program like so:


```bash
docker build -t configmapfilemount:v1.0.0 -f Dockerfile .
```

![](./docker-build.png)
*Building the containerized app*

## Launching a Pod which reads the configMap as a file

Next we define a pod and configMap in `yaml` format,

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: configmapfilemount
spec:
  nodeSelector:
    kubernetes.io/os: windows
  containers:
  - name: configmapfilemount
    image: registry.example.com/configmapfilemount:v1.0.0
    imagePullPolicy: Always
    args: ["C:\\configmapdirectory\\configfile.json"]
    volumeMounts:
      - name: configmapmount
        mountPath: /configmapdirectory
  volumes:
    - name: configmapmount
      configMap:
        name: myconfigmap
---
apiVersion: v1
kind: ConfigMap
metadata:
  name: myconfigmap
data:
  configfile.json: |
    {
      "ConfigKey": "Value"
    }
```

You’ll see above that we specify a `volume` at the pod layer, and give it the name of our configMap.

Next in the container layer, we specify a `volumeMount`, which mounts the `volume` previously specified.

As part of the `volumeMount` we give a new file path where this configMap will live, according to the container.

And finally, we pass `C:\\configmapdirectory\\configfile.json` to the container as the file we wish to print the contents of.

To deploy this pod, we use `kubectl` like so:

```ps1
kubectl apply -f configmapfilemount.yaml
```

![](./configmapcreation.png)
*Deploying the pod and configMap*

Then we can check on the container logs with `kubectl` like so:

```ps1
kubectl logs configmapfilemount
```

![](./configmapfileprint.png)
*App logs which print the contents of the “file”, aka the configMap!*

You’re done! Now you’ve deployed a Windows Kubernetes pod which reads a configMap as a file.
