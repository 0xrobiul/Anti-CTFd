#!/bin/bash
# A minimal shell that works over a plain "nc" connection

echo "Welcome to Anti-CTFd! The flag is in this folder."

while printf 'ctf$ ' && IFS= read -r cmd; do
    eval "$cmd"
done
