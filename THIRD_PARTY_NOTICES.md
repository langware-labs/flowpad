# Third-Party Notices

FlowPad is licensed under the Apache License, Version 2.0 (see `LICENSE` and
`NOTICE`). The components listed here are **not** licensed under the Apache
License, Version 2.0, except where stated. Each remains under its own license
terms, reproduced or referenced below. Nothing in FlowPad's license changes
those terms.

Distributed packages (the Python wheel and the desktop installers) also carry
`THIRD_PARTY_LICENSES.txt`. It is generated at build time and holds the
license texts and attribution notices of the npm and Rust dependencies that
are bundled into that package.

## 1. Components included in this repository

### 1.1 frontend-design skill (Anthropic PBC)

- Location: `flow_sdk/system_projects/flowpad_assistant/.claude/skills/frontend-design/`
- License: Apache License, Version 2.0. The full text is in `LICENSE.txt` in
  that folder; attribution and modifications are in `NOTICE.md` in that folder.
- Copyright: Anthropic PBC.

### 1.2 reveal.js 5.2.0

- Location: `flow_sdk/system_projects/flowpad_assistant/.claude/skills/decker/template/vendor/reveal/`
- License: MIT (full text also in `LICENSE` in that folder).

```text
Copyright (C) 2011-2024 Hakim El Hattab, http://hakim.se, and reveal.js contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.
```

### 1.3 reset.css v4.0 (Eric Meyer)

- Location: `flow_sdk/system_projects/flowpad_assistant/.claude/skills/decker/template/vendor/reveal/reset.css`
- License: public domain, as stated in the file header
  ("License: none (public domain)"). http://meyerweb.com/eric/tools/css/reset/

### 1.4 Basecoat 1.0.2

- Location: `flow_sdk/system_projects/flowpad_assistant/.claude/skills/light-web-app-builder/template/static/vendor/`
  (`basecoat.min.css`, `basecoat.min.js`)
- License: MIT (full text also in `LICENSE-basecoat` in that folder).

```text
MIT License

Copyright (c) 2025 Ronan Berder

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### 1.5 Tailwind CSS 4.3.1 (included in `basecoat.min.css`)

- Location: `flow_sdk/system_projects/flowpad_assistant/.claude/skills/light-web-app-builder/template/static/vendor/basecoat.min.css`
- License: MIT (full text also in `LICENSE-tailwindcss` in that folder).

```text
MIT License

Copyright (c) Tailwind Labs, Inc.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### 1.6 Alpine.js 3.17.5

- Location: `flow_sdk/system_projects/flowpad_assistant/.claude/skills/light-web-app-builder/template/static/vendor/alpine.min.js`
- License: MIT (full text also in `LICENSE-alpine` in that folder).

```text
MIT License

Copyright © 2019-2025 Caleb Porzio and contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### 1.7 xterm.js stylesheet

- Location: `ui/src/styles/xterm.css` (bundled into the web UI)
- Source: https://github.com/xtermjs/xterm.js/blob/master/css/xterm.css
- License: MIT, as stated in the file header.

```text
Copyright (c) 2014 The xterm.js authors. All rights reserved.
Copyright (c) 2012-2013, Christopher Jeffrey (MIT License)
https://github.com/chjj/term.js

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.

Originally forked from (with the author's permission):
  Fabrice Bellard's javascript vt100 for jslinux:
  http://bellard.org/jslinux/
  Copyright (c) 2011 Fabrice Bellard
```

### 1.8 Notification sounds

- Location: `ui/src/assets/sounds/notification/`
- License: Creative Commons Zero (CC0 1.0, public domain dedication),
  https://creativecommons.org/publicdomain/zero/1.0/
- Authors and sources: listed in `CREDITS.md` in that folder.

### 1.9 Document fonts (from `@docx-editor.dev/fonts` 2.46.0)

The Word document editor ships these font files in the built UI. They come
unmodified from the npm package `@docx-editor.dev/fonts`. The full license texts
are in `THIRD_PARTY_LICENSES.txt`, under that package.

- Carlito, Selawik, Noto Sans Arabic, Noto Sans Math, Noto Sans Symbols 2:
  SIL Open Font License 1.1.
- Liberation Sans, Serif and Mono: SIL Open Font License 1.1.
- Caladea: Apache License, Version 2.0.
- TeX Gyre Adventor: GUST Font License (LPPL 1.3c or later).

### 1.10 Standard shape definitions (from `@pptx-editor.dev/core` 0.9.1)

The PowerPoint editor ships, in the built UI, tables of the preset shapes and
text warps. They are generated from `presetShapeDefinitions.xml` and
`presetTextWarpDefinitions.xml` in ECMA-376 Part 1, 5th edition (2016), by Ecma
International, https://ecma-international.org/publications-and-standards/standards/ecma-376/,
and are used under this notice:

```
COPYRIGHT NOTICE

© Ecma International

By obtaining and/or copying this work, you (the licensee) agree that you have read, understood, and will comply with the following terms and conditions.

This document may be copied, published and distributed to others, and certain derivative works of it may be prepared, copied, published, and distributed, in whole or in part, provided that the above copyright notice and this Copyright License and Disclaimer are included on all such copies and derivative works. The only derivative works that are permissible under this Copyright License and Disclaimer are:

(i) works which incorporate all or portion of this document for the purpose of providing commentary or explanation (such as an annotated version of the document),

(ii) works which incorporate all or portion of this document for the purpose of incorporating features that provide accessibility,

(iii) translations of this document into languages other than English and into different formats and

(iv) works by making use of this specification in standard conformant products by implementing (e.g. by copy and paste wholly or partly) the functionality therein.

However, the content of this document itself may not be modified in any way, including by removing the copyright notice or references to Ecma International, except as required to translate it into languages other than English or into a different format.

The official version of an Ecma International document is the English language version on the Ecma International website. In the event of discrepancies between a translated version and the official version, the official version shall govern.

The limited permissions granted above are perpetual and will not be revoked by Ecma International or its successors or assigns.

This document and the information contained herein is provided on an "AS IS" basis and ECMA INTERNATIONAL DISCLAIMS ALL WARRANTIES, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO ANY WARRANTY THAT THE USE OF THE INFORMATION HEREIN WILL NOT INFRINGE ANY OWNERSHIP RIGHTS OR ANY IMPLIED WARRANTIES OF MERCHANTABILITY OR FITNESS FOR A PARTICULAR PURPOSE.
```

## 2. Microsoft runtime components

These components are Microsoft software. They are **not** licensed under the
Apache License, Version 2.0. They are subject to Microsoft's own license terms.

### 2.1 Microsoft C++ Standard Library DLL (`msvcp140.dll`)

- Location: `flow_sdk/rag/vcruntime/win-amd64/msvcp140.dll` and
  `flow_sdk/rag/vcruntime/win-arm64/msvcp140.dll` (included in the Python wheel)
- Product: Microsoft Visual C++ Runtime, file version 14.44.35211.0,
  unmodified and digitally signed by Microsoft Corporation.
- Copyright: (c) Microsoft Corporation. All rights reserved.
- Terms: Microsoft Visual C++ Runtime redistributable files are subject to the
  Microsoft Software License Terms for Visual Studio and the Visual Studio
  distributable-code list:
  https://learn.microsoft.com/cpp/windows/redistributing-visual-cpp-files
- Use: loaded only on Windows, and only when the Visual C++ Runtime is not
  already installed, by the `usearch` vector index. See
  `flow_sdk/rag/vcruntime/README.md`.

### 2.2 Microsoft C Runtime linked into first-party Windows binaries

- `flow-rs.exe` and `flowpad-install.exe` are first-party FlowPad programs.
  They are built with the Microsoft C/C++ toolchain and statically link
  Microsoft C Runtime library code (`+crt-static`, see
  `flow_sdk/rust/.cargo/config.toml`).
- The FlowPad source code of these programs is licensed under
  `MIT OR Apache-2.0` (see `flow_sdk/rust/LICENSE-MIT` and
  `flow_sdk/rust/LICENSE-APACHE`). The Microsoft C Runtime code linked into
  them remains subject to Microsoft's license terms and is not licensed under
  the Apache License or the MIT License.
- Copyright: (c) Microsoft Corporation. All rights reserved.

## 3. Bundled dependencies

The npm and Rust dependencies compiled or bundled into distributed packages are
listed, with their license texts and copyright notices, in
`THIRD_PARTY_LICENSES.txt` inside each package. That file is generated by
`scripts/third-party-licenses.js` during the release build. Python
dependencies are installed separately by the package installer and are not
bundled.
