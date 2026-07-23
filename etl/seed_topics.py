"""
Fase 6 — Seed de tópicos do edital TJCE 2026 F06
  Insere (ou atualiza via upsert) os tópicos na coleção `topics`.
  Idempotente: re-execução não duplica registros.

Estrutura de cada documento:
  edital_ref   : identificador único do edital
  disciplina   : área/matéria (usado em taxonomy.disciplina)
  assunto      : tópico específico dentro da disciplina
  subtopicos   : lista de sub-itens do edital
  keywords     : palavras-chave para classificação automática (fase 3)
  schema_version, created_at, updated_at
"""

from datetime import datetime, timezone

from pymongo import UpdateOne

from db.client import get_db

EDITAL_REF = "TJCE_2026_F06"

# ─── Dados do edital ──────────────────────────────────────────────────────────
#
# Fonte: Edital TJCE 2026, Cargo F06 – Analista Judiciário (Área TI)
# Os tópicos de Conhecimentos Específicos foram inferidos a partir de
# editais anteriores de TRT/TCE para o mesmo cargo (FCC, 2008-2017).
# Ajuste conforme publicação oficial.

_TOPICS_RAW = [
    # ─── Conhecimentos Básicos ────────────────────────────────────────────────
    {
        "disciplina": "Língua Portuguesa",
        "assunto": "Compreensão e interpretação de textos",
        "subtopicos": ["Leitura e análise textual", "Inferências", "Ponto de vista do autor"],
        "keywords": ["texto", "interpretação", "leitura", "inferência", "coesão", "coerência", "parágrafo", "paráfrase", "fragmento", "trecho", "passagem", "autor", "ponto de vista"],
    },
    {
        "disciplina": "Língua Portuguesa",
        "assunto": "Ortografia e gramática",
        "subtopicos": ["Ortografia oficial", "Acentuação gráfica", "Crase", "Pontuação", "Morfologia", "Sintaxe da oração"],
        "keywords": ["ortografia", "acentuação", "crase", "vírgula", "concordância", "regência", "sujeito", "predicado", "frase", "oração", "período", "verbo", "pronome", "substantivo", "adjetivo", "advérbio", "preposição", "conjunção", "voz passiva", "voz ativa", "gramática", "flexão", "conjugação", "locução", "sintaxe", "morfologia", "pontuação"],
    },
    {
        "disciplina": "Língua Portuguesa",
        "assunto": "Semântica e estilística",
        "subtopicos": ["Sinonímia e antonímia", "Polissemia", "Figuras de linguagem"],
        "keywords": ["sinônimo", "antônimo", "polissemia", "metáfora", "metonímia", "eufemismo"],
    },
    {
        "disciplina": "Língua Portuguesa",
        "assunto": "Redação oficial",
        "subtopicos": ["Manual de redação da Presidência", "Ofício", "Memorando", "Exposição de motivos"],
        "keywords": ["redação oficial", "ofício", "memorando", "relatório", "ata", "requerimento"],
    },
    {
        "disciplina": "Raciocínio Lógico",
        "assunto": "Lógica proposicional",
        "subtopicos": ["Proposições", "Conectivos lógicos", "Tabelas-verdade", "Tautologia e contradição", "Equivalências lógicas"],
        "keywords": ["proposição", "conjunção", "disjunção", "condicional", "bicondicional", "negação", "tabela verdade", "tautologia"],
    },
    {
        "disciplina": "Raciocínio Lógico",
        "assunto": "Raciocínio dedutivo e quantitativo",
        "subtopicos": ["Silogismo", "Sequências numéricas", "PA e PG", "Conjuntos", "Porcentagem"],
        "keywords": ["dedução", "silogismo", "sequência", "progressão aritmética", "progressão geométrica", "conjuntos", "porcentagem", "taxa", "juro", "desconto", "probabilidade", "combinação", "permutação", "arranjo", "razão", "proporção", "média aritmética", "média", "problema", "raciocínio", "estatística", "desvio padrão", "variância", "moda", "mediana"],
    },
    {
        "disciplina": "Direito Constitucional",
        "assunto": "Princípios e direitos fundamentais",
        "subtopicos": ["Princípios fundamentais da CF/88", "Direitos e deveres individuais e coletivos", "Remédios constitucionais", "Direitos sociais"],
        "keywords": ["CF/88", "constituição", "princípio", "direito fundamental", "habeas corpus", "mandado de segurança", "ação popular", "Supremo Tribunal Federal", "Supremo Tribunal", "direitos e garantias", "direitos fundamentais", "República Federativa", "soberania", "cidadania", "dignidade"],
    },
    {
        "disciplina": "Direito Constitucional",
        "assunto": "Organização do Estado e Poder Judiciário",
        "subtopicos": ["Organização político-administrativa", "Poder Judiciário", "STF", "CNJ", "Magistratura"],
        "keywords": ["poder judiciário", "STF", "STJ", "CNJ", "juiz", "magistrado", "competência", "organização judiciária", "Supremo Tribunal Federal", "Superior Tribunal de Justiça", "Conselho Nacional de Justiça", "tribunal", "comarca"],
    },
    {
        "disciplina": "Direito Administrativo",
        "assunto": "Princípios e atos administrativos",
        "subtopicos": ["Princípios LIMPE", "Atos administrativos: conceito e atributos", "Extinção dos atos administrativos", "Controle da Administração"],
        "keywords": ["legalidade", "impessoalidade", "moralidade", "publicidade", "eficiência", "ato administrativo", "anulação", "revogação"],
    },
    {
        "disciplina": "Direito Administrativo",
        "assunto": "Licitações e contratos (Lei 14.133/2021)",
        "subtopicos": ["Modalidades de licitação", "Pregão eletrônico", "Dispensa e inexigibilidade", "Contratos administrativos"],
        "keywords": ["licitação", "concorrência", "pregão", "tomada de preços", "convite", "dispensa", "inexigibilidade", "contrato administrativo", "lei 14.133"],
    },
    {
        "disciplina": "Direito Administrativo",
        "assunto": "Servidores públicos e processo administrativo",
        "subtopicos": ["Provimento e vacância", "Direitos e deveres", "Responsabilidade", "Processo administrativo (Lei 9.784/99)", "Improbidade administrativa"],
        "keywords": ["servidor público", "estabilidade", "vencimento", "cargo público", "processo administrativo", "contraditório", "ampla defesa", "improbidade"],
    },
    # ─── Conhecimentos Específicos – TI ──────────────────────────────────────
    {
        "disciplina": "Engenharia de Software",
        "assunto": "Processos e ciclo de vida",
        "subtopicos": ["Modelos de processo (cascata, espiral, incremental)", "ABNT NBR ISO/IEC/IEEE 12207:2021", "MR-MPS-SW 2023", "CMMI-DEV v2.0", "Processos ágeis – Scrum, XP e Kanban", "Gestão da configuração", "Versionamento semântico", "Code review"],
        "keywords": ["cascata", "espiral", "incremental", "RUP", "Scrum", "XP", "Kanban", "ciclo de vida", "sprint", "backlog", "manifesto ágil", "iteração", "CMMI-DEV", "ISO/IEC/IEEE 12207", "MPS-SW", "gestão da configuração", "versionamento semântico", "code review"],
    },
    {
        "disciplina": "Engenharia de Software",
        "assunto": "Análise e modelagem (UML)",
        "subtopicos": ["Levantamento e análise de requisitos", "Rastreabilidade de requisitos", "Casos de uso", "Diagrama de classes", "Diagrama de sequência", "Diagrama de atividades", "Diagrama de estado", "Diagrama de componentes", "BPMN"],
        "keywords": ["UML", "BPMN", "caso de uso", "diagrama de classes", "diagrama de sequência", "diagrama de atividades", "diagrama de estado", "requisito funcional", "requisito não-funcional", "rastreabilidade"],
    },
    {
        "disciplina": "Engenharia de Software",
        "assunto": "Padrões de projeto e arquitetura",
        "subtopicos": ["GoF: criacionais, estruturais, comportamentais", "Arquitetura MVC", "SOA", "Microsserviços", "REST", "Arquitetura hexagonal"],
        "keywords": ["design pattern", "GoF", "Singleton", "Factory", "Observer", "Strategy", "Decorator", "Facade", "MVC", "SOA", "microsserviços", "arquitetura hexagonal"],
    },
    {
        "disciplina": "Engenharia de Software",
        "assunto": "Qualidade e teste de software",
        "subtopicos": ["CMMI e MPS.BR", "ISO 25010 (qualidade de produto)", "Métricas e pontos de função", "Teste caixa-branca e caixa-preta", "Tipos de testes (funcional, não funcional, desempenho, carga, estresse, segurança, usabilidade)", "TDD e BDD", "Integração contínua / DevOps"],
        "keywords": ["CMMI", "MPS.BR", "ISO 25010", "pontos de função", "pontos por função", "análise de pontos de função", "APF", "teste unitário", "teste de integração", "teste de sistema", "teste de aceitação", "teste funcional", "teste não funcional", "desempenho", "carga", "estresse", "segurança", "usabilidade", "TDD", "BDD", "caixa-branca", "caixa-preta", "cobertura", "CI/CD", "DevOps", "qualidade de software", "métricas"],
    },
    {
        "disciplina": "Banco de Dados",
        "assunto": "Modelagem relacional",
        "subtopicos": ["Modelo Entidade-Relacionamento", "Modelo relacional", "Normalização (1FN, 2FN, 3FN, BCNF)", "Álgebra relacional"],
        "keywords": ["modelo ER", "entidade", "atributo", "relacionamento", "chave primária", "chave estrangeira", "normalização", "1FN", "2FN", "3FN", "BCNF"],
    },
    {
        "disciplina": "Banco de Dados",
        "assunto": "SQL e administração de SGBDs",
        "subtopicos": ["DDL, DML, DCL, TCL", "Consultas SQL (SELECT, JOIN, subquery)", "CTE e funções analíticas (window functions)", "Stored procedures, triggers, views", "Transações e ACID", "Índices e otimização", "Backup e recovery", "PostgreSQL 14/15", "Oracle 19c", "H2 Database"],
        "keywords": ["SQL", "SELECT", "JOIN", "GROUP BY", "subquery", "CTE", "window function", "stored procedure", "trigger", "view", "transação", "ACID", "índice", "explain plan", "backup", "PostgreSQL", "Oracle 19c", "H2"],
    },
    {
        "disciplina": "Banco de Dados",
        "assunto": "NoSQL e Big Data",
        "subtopicos": ["Bancos NoSQL (documento, chave-valor, wide column, grafo)", "MongoDB", "Redis", "Cassandra", "Hadoop / Spark", "Data Warehouse e OLAP"],
        "keywords": ["NoSQL", "MongoDB", "Redis", "Cassandra", "Hadoop", "Spark", "MapReduce", "HDFS", "data warehouse", "OLAP", "ETL", "star schema", "CAP theorem"],
    },
    {
        "disciplina": "Redes de Computadores",
        "assunto": "Modelos, protocolos e endereçamento",
        "subtopicos": ["Modelo OSI e TCP/IP", "Protocolos TCP, UDP, IP, ICMP, ARP", "Endereçamento IPv4 e IPv6", "Sub-redes e CIDR", "Roteamento (OSPF, BGP, RIP)"],
        "keywords": ["OSI", "TCP/IP", "TCP", "UDP", "IP", "ICMP", "ARP", "DNS", "DHCP", "IPv4", "IPv6", "CIDR", "NAT", "OSPF", "BGP", "roteamento", "comutação de circuitos", "comutação de pacotes", "multiplexação", "largura de banda", "protocolo", "pacote", "datagrama"],
    },
    {
        "disciplina": "Redes de Computadores",
        "assunto": "Redes locais e serviços",
        "subtopicos": ["Ethernet e Wi-Fi (802.11)", "Switch, VLAN, STP", "DNS, DHCP, HTTP/S, FTP, SMTP", "Cabeamento estruturado", "Qualidade de serviço (QoS)"],
        "keywords": ["Ethernet", "Wi-Fi", "802.11", "switch", "VLAN", "STP", "DNS", "DHCP", "HTTP", "HTTPS", "FTP", "SMTP", "POP3", "IMAP", "cabeamento estruturado", "QoS"],
    },
    {
        "disciplina": "Redes de Computadores",
        "assunto": "Cloud computing e virtualização",
        "subtopicos": ["IaaS, PaaS, SaaS", "AWS, Azure, Google Cloud", "Virtualização (VMware, Hyper-V)", "Containers (Docker, Kubernetes)"],
        "keywords": ["cloud", "IaaS", "PaaS", "SaaS", "AWS", "Azure", "Google Cloud", "virtualização", "VMware", "Hyper-V", "Docker", "Kubernetes", "container"],
    },
    {
        "disciplina": "Segurança da Informação",
        "assunto": "Conceitos, criptografia e autenticação",
        "subtopicos": ["Princípios CID", "Criptografia simétrica e assimétrica", "Hash (MD5, SHA)", "Assinatura e certificado digital", "PKI", "Autenticação multifator", "SSO, LDAP, Active Directory", "RBAC"],
        "keywords": ["confidencialidade", "integridade", "disponibilidade", "criptografia", "AES", "DES", "RSA", "hash", "SHA", "assinatura digital", "certificado digital", "PKI", "MFA", "SSO", "LDAP", "RBAC"],
    },
    {
        "disciplina": "Segurança da Informação",
        "assunto": "Vulnerabilidades, ataques e normas",
        "subtopicos": ["OWASP Top 10 (SQL Injection, XSS, CSRF)", "Malware e engenharia social", "Firewall, IDS/IPS, VPN", "ISO 27001/27002", "LGPD", "Gestão de riscos"],
        "keywords": ["SQL injection", "XSS", "CSRF", "buffer overflow", "ransomware", "phishing", "firewall", "IDS", "IPS", "VPN", "ISO 27001", "ISO 27002", "LGPD", "gestão de riscos", "NIST"],
    },
    {
        "disciplina": "Governança e Gestão de TI",
        "assunto": "ITIL e COBIT",
        "subtopicos": ["ITIL v4: práticas de gerenciamento de serviços", "Central de serviços, incidentes, problemas, mudanças", "SLA e OLA", "COBIT 2019: domínios EDM, APO, BAI, DSS, MEA", "Gestão de riscos de TI (ABNT NBR ISO 31000:2018)", "Gestão financeira de TI (TCO, ROI, CAPEX, OPEX, FinOps)", "PDTI/PETI"],
        "keywords": ["ITIL", "COBIT", "service desk", "incidente", "problema", "mudança", "SLA", "OLA", "catálogo de serviços", "EDM", "APO", "BAI", "DSS", "MEA", "governança de TI", "ISO 31000", "risco", "TCO", "ROI", "CAPEX", "OPEX", "FinOps", "PDTI", "PETI", "PDTIC", "PETIC"],
    },
    {
        "disciplina": "Governança e Gestão de TI",
        "assunto": "Gestão de projetos",
        "subtopicos": ["PMBOK 7ª ed.: domínios e princípios", "Escopo, tempo, custo, qualidade, riscos", "Gestão de portfólio de projetos e produtos digitais", "Gestão de stakeholders e comunicação", "Scrum como framework de gestão", "Gerenciamento ágil com Kanban"],
        "keywords": ["PMBOK", "projeto", "escopo", "cronograma", "custo", "qualidade", "risco", "partes interessadas", "stakeholder", "comunicação", "integração", "WBS", "EAP", "portfólio", "produto digital", "Scrum", "sprint", "Kanban"],
    },
    {
        "disciplina": "Governança e Gestão de TI",
        "assunto": "PDPJ-Br e normativos CNJ",
        "subtopicos": ["Plataforma Digital do Poder Judiciário Brasileiro (PDPJ-Br)", "Interoperabilidade, padronização e governança de dados", "Resoluções CNJ nº 522/2023, nº 396/2021, nº 335/2020", "Portarias CNJ nº 252/2020, nº 253/2020, nº 284/2021, nº 131/2021 e nº 162/2021", "MoReq-Jus"],
        "keywords": ["PDPJ-Br", "Plataforma Digital do Poder Judiciário", "CNJ 522/2023", "CNJ 396/2021", "CNJ 335/2020", "Portaria CNJ 252/2020", "Portaria CNJ 253/2020", "Portaria CNJ 284/2021", "Portaria CNJ 131/2021", "Portaria CNJ 162/2021", "MoReq-Jus", "interoperabilidade", "governança de dados"],
    },
    {
        "disciplina": "Sistemas Operacionais",
        "assunto": "Conceitos de SO",
        "subtopicos": ["Processos e threads", "Escalonamento de CPU", "Gerência de memória (paginação, segmentação)", "Sistemas de arquivos", "Entrada/Saída"],
        "keywords": ["processo", "thread", "escalonamento", "FCFS", "SJF", "round-robin", "deadlock", "memória virtual", "paginação", "segmentação", "sistema de arquivos", "FAT", "NTFS", "ext4", "processador", "hardware", "memória RAM", "disco rígido", "CPU", "periférico", "firmware", "BIOS", "UEFI"],
    },
    {
        "disciplina": "Sistemas Operacionais",
        "assunto": "Linux e Windows Server",
        "subtopicos": ["Comandos Linux (shell, bash)", "Permissões e gerência de usuários Linux", "Windows Server: Active Directory, Group Policy", "PowerShell"],
        "keywords": ["Linux", "bash", "shell", "chmod", "chown", "cron", "systemd", "rpm", "apt", "Windows Server", "Active Directory", "Group Policy", "PowerShell", "IIS"],
    },
    {
        "disciplina": "Desenvolvimento de Sistemas",
        "assunto": "Programação orientada a objetos e Java",
        "subtopicos": ["Conceitos OO: herança, polimorfismo, encapsulamento", "Java: JVM, JDK, coleções, exceções", "Spring Framework, Spring Boot e Spring Cloud", "JPA/Hibernate/Hibernate Envers", ".NET", "SOLID", "TDD e BDD", "Git e GitFlow"],
        "keywords": ["OOP", "herança", "polimorfismo", "encapsulamento", "abstração", "interface", "SOLID", "Java", "JVM", "Spring", "Spring Boot", "Spring Cloud", "Hibernate", "Hibernate Envers", "JPA", "servlets", "Maven", "C#", ".NET", "TDD", "BDD", "Git", "GitFlow", "pull request", "code review"],
    },
    {
        "disciplina": "Desenvolvimento de Sistemas",
        "assunto": "Desenvolvimento Web e integrações",
        "subtopicos": ["HTML5, CSS3, JavaScript", "REST e GraphQL", "Web Services SOAP/WSDL", "XML e JSON", "Microsserviços e API Gateway", "Service Discovery (Eureka)", "Zuul", "Swagger", "Keycloak", "OAuth2", "RabbitMQ", "Kubernetes e Rancher", "CI/CD"],
        "keywords": ["HTML", "CSS", "JavaScript", "TypeScript", "REST", "RESTful", "GraphQL", "SOAP", "WSDL", "XML", "JSON", "API", "microsserviços", "API gateway", "Eureka", "Zuul", "Swagger", "Keycloak", "OAuth2", "mensageria", "RabbitMQ", "webhook", "Kubernetes", "Rancher", "CI/CD", "pipeline", "planilha", "Excel", "MS-Excel", "LibreOffice", "célula", "fórmula", "Calc"],
    },
    {
        "disciplina": "Desenvolvimento de Sistemas",
        "assunto": "Estruturas de dados e algoritmos",
        "subtopicos": ["Arrays, listas, pilhas e filas", "Árvores (AVL, B-tree)", "Grafos e algoritmos de busca (BFS, DFS)", "Ordenação e busca", "Complexidade Big-O"],
        "keywords": ["array", "lista ligada", "pilha", "fila", "árvore", "AVL", "B-tree", "grafo", "BFS", "DFS", "Dijkstra", "quicksort", "mergesort", "Big O", "hash table"],
    },
    {
        "disciplina": "Legislação de TI",
        "assunto": "LGPD e privacidade",
        "subtopicos": ["Lei 13.709/2018 (LGPD)", "Bases legais para tratamento", "Direitos do titular", "DPO e ANPD", "Incidentes de segurança"],
        "keywords": ["LGPD", "lei 13709", "dado pessoal", "dado sensível", "titular", "controlador", "operador", "DPO", "ANPD", "consentimento", "base legal", "incidente"],
    },
    {
        "disciplina": "Legislação de TI",
        "assunto": "Marco Civil e acesso à informação",
        "subtopicos": ["Marco Civil da Internet (Lei 12.965/2014)", "Lei de Acesso à Informação (Lei 12.527/2011)", "Crimes cibernéticos (Lei 12.737/2012)"],
        "keywords": ["Marco Civil", "neutralidade de rede", "privacidade", "provedores", "lei 12965", "LAI", "acesso à informação", "transparência", "sigilo", "crime informático", "lei 12737", "lei Carolina Dieckmann"],
    },
]


# ─── Seed ────────────────────────────────────────────────────────────────────


def run() -> None:
    db  = get_db()
    now = datetime.now(timezone.utc)

    ops = [
        UpdateOne(
            # chave de idempotência: (edital_ref, disciplina, assunto)
            filter={
                "edital_ref": EDITAL_REF,
                "disciplina": t["disciplina"],
                "assunto":    t["assunto"],
            },
            update={
                "$set": {
                    "schema_version": 1,
                    "edital_ref":     EDITAL_REF,
                    "disciplina":     t["disciplina"],
                    "assunto":        t["assunto"],
                    "subtopicos":     t["subtopicos"],
                    "keywords":       t["keywords"],
                    "updated_at":     now,
                },
                "$setOnInsert": {"created_at": now},
            },
            upsert=True,
        )
        for t in _TOPICS_RAW
    ]

    result = db.topics.bulk_write(ops, ordered=False)
    print(
        f"[Fase 6] Topics — inseridos: {result.upserted_count} | "
        f"atualizados: {result.modified_count} | "
        f"total no edital: {len(_TOPICS_RAW)}"
    )
    print(f"  Total documentos em topics: {db.topics.count_documents({})}")
