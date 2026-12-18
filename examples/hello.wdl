version 1.0

workflow hello {
    scatter (i in range(2)) {
        call greet { input: index = i }
    }
    output {
        Array[String] greetings = greet.message
    }
}

task greet {
    input { Int index }
    command <<<
        echo "hello ~{index}"
    >>>
    output { String message = read_string(stdout()) }
    runtime {
        docker: "ubuntu:22.04"
        cpu: 1
        memory: "256 MiB"
    }
}
