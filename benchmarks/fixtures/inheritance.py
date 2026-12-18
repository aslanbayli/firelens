"""A second independent probe for inheritance, protocol and trait edges."""

# Each source places one parent and one child in the same compilation unit.
# Tests look for the directed edge between these names, independent of aliases.
EXAMPLES = {
    "python": ("py", "class Base: pass\nclass Derived(Base): pass"),
    "javascript": ("js", "class Base {}\nclass Derived extends Base {}"),
    "jsx": ("jsx", "class Base {}\nclass Derived extends Base {}"),
    "typescript": ("ts", "class Base {}\nclass Derived extends Base {}"),
    "tsx": ("tsx", "class Base {}\nclass Derived extends Base {}"),
    "go": ("go", "package demo\ntype Base struct {}\ntype Derived struct { Base }"),
    "rust": (
        "rs",
        "trait Base { fn fee(&self); }\nstruct Derived;\nimpl Base for Derived { fn fee(&self) {} }",
    ),
    "java": ("java", "class Base {}\nclass Derived extends Base {}"),
    "kotlin": ("kt", "open class Base {}\nclass Derived : Base() {}"),
    "csharp": ("cs", "class Base {}\nclass Derived : Base {}"),
    "cpp": ("cpp", "class Base {};\nclass Derived : public Base {};"),
    "objc": ("m", "@interface Base\n@end\n@interface Derived : Base\n@end"),
    "ruby": ("rb", "class Base\nend\nclass Derived < Base\nend"),
    "php": ("php", "<?php\nclass Base {}\nclass Derived extends Base {}"),
    "swift": ("swift", "protocol Base {}\nclass Derived : Base {}"),
    "scala": ("scala", "trait Base {}\nclass Derived extends Base {}"),
    "dart": ("dart", "class Base {}\nclass Derived extends Base {}"),
    "powershell": ("ps1", "class Base {}\nclass Derived : Base {}"),
    "julia": ("jl", "abstract type Base end\nstruct Derived <: Base\nend"),
    "groovy": ("groovy", "class Base {}\nclass Derived extends Base {}"),
    "vbnet": (
        "vb",
        "Class Base\nEnd Class\nClass Derived\n    Inherits Base\nEnd Class",
    ),
    "solidity": ("sol", "contract Base {}\ncontract Derived is Base {}"),
    "pascal": (
        "pas",
        "unit Forms;\ninterface\ntype Base = class end;\nDerived = class(Base) end;\nimplementation\nend.",
    ),
}
