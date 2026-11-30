# One GPU machine on AWS for the lab.
#
# STATUS: written, not run (26 November 2026). Read it before you apply it.
#
#   terraform init
#   terraform apply -var my_ip=$(curl -s https://checkip.amazonaws.com)/32 -var key_name=<your EC2 key pair>
#   ...
#   terraform destroy      # do not forget
#
# Needs a quota of at least 4 vCPUs for "Running On-Demand G and VT instances".

terraform {
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.0" }
  }
}

variable "region"        { default = "us-east-1" }
variable "instance_type" { default = "g4dn.xlarge" } # 4 vCPUs, 16 GB, one NVIDIA T4
variable "my_ip"         { description = "Your public IP as a /32. SSH and the lab ports are open to this address only." }
variable "key_name"      { description = "Name of an existing EC2 key pair." }

provider "aws" {
  region = var.region
}

# An Amazon-maintained image with the NVIDIA driver already installed.
# Check the name filter still matches a current image before applying.
data "aws_ami" "gpu" {
  most_recent = true
  owners      = ["amazon"]
  filter {
    name   = "name"
    values = ["Deep Learning Base OSS Nvidia Driver GPU AMI (Ubuntu 24.04)*"]
  }
}

data "aws_vpc" "default" {
  default = true
}

resource "aws_security_group" "lab" {
  name_prefix = "ai-reliability-lab-"
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description = "SSH, the gateway and the trace viewer, from you only"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = [var.my_ip]
  }
  ingress {
    from_port   = 30080
    to_port     = 30080
    protocol    = "tcp"
    cidr_blocks = [var.my_ip]
  }
  ingress {
    from_port   = 30686
    to_port     = 30686
    protocol    = "tcp"
    cidr_blocks = [var.my_ip]
  }
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_instance" "lab" {
  ami                    = data.aws_ami.gpu.id
  instance_type          = var.instance_type
  key_name               = var.key_name
  vpc_security_group_ids = [aws_security_group.lab.id]

  root_block_device {
    volume_size = 100 # GB. Model weights and container images are large.
  }

  # Installs k3s and the NVIDIA container toolkit. The rest is done by hand,
  # from aws/README.md, so that each step is seen.
  user_data = <<-BOOT
    #!/bin/bash
    set -eux
    curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
    curl -fsSL https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
      | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' \
      > /etc/apt/sources.list.d/nvidia-container-toolkit.list
    apt-get update && apt-get install -y nvidia-container-toolkit make
    curl -sfL https://get.k3s.io | INSTALL_K3S_EXEC="--write-kubeconfig-mode 644" sh -
  BOOT

  tags = {
    Name = "ai-reliability-lab"
  }
}

output "ssh" {
  value = "ssh ubuntu@${aws_instance.lab.public_ip}"
}
output "gateway" {
  value = "http://${aws_instance.lab.public_ip}:30080"
}
output "traces" {
  value = "http://${aws_instance.lab.public_ip}:30686"
}
