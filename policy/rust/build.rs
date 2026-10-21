fn main() {
    println!("cargo:rerun-if-changed=src/adaptive_policy.cpp");
    println!("cargo:rerun-if-changed=include/adaptive_policy.h");
    cc::Build::new()
        .cpp(true)
        .std("c++17")
        .file("src/adaptive_policy.cpp")
        .include("include")
        .warnings(true)
        .compile("adaptive_policy");
}
