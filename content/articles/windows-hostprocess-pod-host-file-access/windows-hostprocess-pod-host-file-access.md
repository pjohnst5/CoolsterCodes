+++
title = "Windows HostProcess Pod Host File Access"
hook = "Mountins a Windows filesystem from within a pod"
image = "./folder.jpg"
published_at = 2022-04-11T20:53:30-06:00
tags = ["Windows", "Kubernetes", "Tutorials"]
youtube = "https://youtu.be/R16AAmyuvOE"
+++

Here we will mount a file from the underlying host, into a Windows [HostProcess](https://kubernetes.io/docs/tasks/configure-pod-container/create-hostprocess-pod/#:~:text=Windows%20HostProcess%20containers%20enable%20you,given%20the%20appropriate%20user%20privileges.) pod on Kubernetes.

HostProcess pods are great for privileged access to host files [without manual permissions changes](/windows-pod-host-file-mount-on-kubernetes/#change-the-text-file-permissions).

> [Source code](https://github.com/coolstercodes/Tutorials/tree/main/tutorials/windows-hostprocess-pod-host-file-access)

## Prepare a HostProcess capable Kubernetes cluster

Use a Kubernetes cluster with a Windows worker node, containerd, and HostProcess
support enabled. Configure `kubectl` to use its context and keep credentials for
remote access to the Windows node.

The manifest below uses `registry.example.com` as a placeholder. Tag and push the
built image to your own registry, then replace that hostname in the manifest.
Match the Windows container base image to the node's supported Windows version.

## Make a HostProcess pod

The HostProcess pod we will use is a simple go-lang application which reads and writes to a specified file.

``` go
package main

import (
	"fmt"
	"io/ioutil"
	"os"
	"time"
)

func main() {
	hostFileToReadLocation := os.Args[1]
	hostFileToWriteLocation := os.Args[2]

	fmt.Printf("host file to read: %s\n", hostFileToReadLocation)
	fmt.Printf("host file to write: %s\n", hostFileToWriteLocation)

	// Read host file from inside the container!
	content, err := ioutil.ReadFile(hostFileToReadLocation)
	if err != nil {
		fmt.Printf("Error from reading: %v\n", err)
	}
	text := string(content)
	fmt.Println(text)

	// Write to host file from inside the container!
	f, err := os.OpenFile(hostFileToWriteLocation, os.O_APPEND|os.O_WRONLY|os.O_CREATE, 0600)
	if err != nil {
		fmt.Printf("Error opening file to write: %v\n", err)
	}
	if _, err = f.WriteString("Hello from the container!\n"); err != nil {
		fmt.Printf("Error writing to file: %v\n", err)
	}

	// Sleep
	time.Sleep(1 * time.Hour)
}
```

``` docker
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

```bash
docker build -t windowspodfilemount:v1.0.0 -f Dockerfile .
```

Upon execution of `docker build`, you should see output such as:

![](./dockerbuild.png)
*Building docker image of an go-lang app which reads and writes to specified file*

## RDP and create a host file

We will RDP to the Windows VM and create a file called `hostfile.txt` that simply contains `Hello from the host`.

We do this simply to demonstrate how the HostProcess pod will be able to read and write to this file.

Connect using the Windows node's RDP address and credentials. The example below
uses `C:\users\Example\hostfile.txt`; replace `Example` with your Windows username
both when creating the file and in the pod arguments.

![](./hosfile.png)
*Create a text file*

## Deploy the HostProcess Pod

You may notice a lack of a manual permissions step, [such as with normal Windows pods](/windows-pod-host-file-mount-on-kubernetes/#change-the-text-file-permissions).

This is because HostProcess pods run as, host processes, and can have elevated permissions.

The `hostprocesspod.yaml` shows this with `runAsUserName`, which lets you specify the permissions you want the pod to have.

From the [Kubernetes docs](https://kubernetes.io/docs/tasks/configure-pod-container/configure-runasusername/#windows-username-limitations):
“Examples of acceptable values for the `runAsUserName` field: `ContainerAdministrator`, `ContainerUser`, `NT AUTHORITY\\NETWORK SERVICE`, `NT AUTHORITY\\LOCAL SERVICE`.”

I [discovered though](https://kubernetes.io/docs/tasks/configure-pod-container/create-hostprocess-pod/#choosing-a-user-account) you can also specify the following for even more privileged access: `NT AUTHORITY\\SYSTEM`.

``` yaml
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
      runAsUserName: "NT AUTHORITY\\SYSTEM" # This lets the pod have elevated permissions
  hostNetwork: true
  containers:
  - name: winpodfilemount
    image: registry.example.com/windowspodfilemount:v1.0.0
    imagePullPolicy: Always
    args: ["C:\\users\\Example\\hostfile.txt", "C:\\users\\Example\\hostfile.txt"]
    command: ["%CONTAINER_SANDBOX_MOUNT_POINT%/usr/local/bin/app.exe"]
```

```bash
kubectl apply -f hostprocesspod.yaml
```

```bash
kubectl logs hostprocesspod
```

Upon deployment using the above `kubectl` command, and inspecting the logs we’ll see:

![](./logs.png)
*HostProcess pod logs*

## Verify

RDP back onto the host VM and see if the file changed:

![](./hello.png)
*The hostfile.txt file changed!*

You did it! You launched a Windows HostProcess pod that lets you access host files without a manual permissions step, congratulations.
