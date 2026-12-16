def pagination_bounds(page, page_size, total_rows):
    """Return a clamped page number, page count, offset, and limit."""
    page_size = max(1, int(page_size))
    total_rows = max(0, int(total_rows))
    total_pages = max(1, (total_rows + page_size - 1) // page_size)
    page = min(max(1, int(page)), total_pages)
    return page, total_pages, (page - 1) * page_size, page_size


def build_product_options_query():
    return """
        SELECT TRIM(produto) AS produto
        FROM romaneio_itens
        WHERE produto IS NOT NULL AND TRIM(produto) <> ''
        UNION
        SELECT TRIM(nome) AS produto
        FROM produtos
        WHERE nome IS NOT NULL AND TRIM(nome) <> ''
        ORDER BY produto
    """


def build_receipt_summary_queries(db_type, filters, limit, offset):
    placeholder = "%s" if db_type == "postgres" else "?"
    date_expression = (
        "TO_DATE(SPLIT_PART(COALESCE(r.data_recebimento, ''), ' ', 1), 'DD/MM/YYYY')"
        if db_type == "postgres"
        else "DATE(SUBSTR(r.data_recebimento, 7, 4) || '-' || SUBSTR(r.data_recebimento, 4, 2) || '-' || SUBSTR(r.data_recebimento, 1, 2))"
    )
    where = []
    params = []
    tipo, loja, produto, data_inicio, data_fim, fornecedor, conferente = filters

    if tipo != "TODOS OS TIPOS":
        where.append(f"LOWER(COALESCE(r.tipo_operacao, '')) LIKE LOWER({placeholder})")
        params.append(f"%{tipo}%")
    if loja != "TODAS AS LOJAS":
        where.append(
            f"(LOWER(COALESCE(r.loja, '')) LIKE LOWER({placeholder}) "
            f"OR LOWER(COALESCE(r.loja_destino, '')) LIKE LOWER({placeholder}))"
        )
        params.extend((f"%{loja}%", f"%{loja}%"))
    if produto != "TODOS OS PRODUTOS":
        where.append(f"i.produto = {placeholder}")
        params.append(produto)
    if fornecedor != "TODOS OS FORNECEDORES":
        where.append(f"COALESCE(r.fornecedor, '') = {placeholder}")
        params.append(fornecedor)
    if conferente != "TODOS OS CONFERENTES":
        where.append(f"COALESCE(r.conferente, '') = {placeholder}")
        params.append(conferente)
    if data_inicio and data_fim:
        where.append(f"{date_expression} BETWEEN {placeholder} AND {placeholder}")
        params.extend((data_inicio, data_fim))

    where_sql = f" WHERE {' AND '.join(where)}" if where else ""
    joins = " FROM romaneio_itens i JOIN romaneios r ON r.id = i.romaneio_id"
    grouping = " GROUP BY r.loja, r.tipo_operacao, r.fornecedor, r.conferente"
    count_query = (
        f"SELECT COUNT(*) FROM (SELECT r.loja, r.tipo_operacao, r.fornecedor, r.conferente"
        f"{joins}{where_sql}{grouping}) AS grupos"
    )
    page_query = f"""
        SELECT r.loja AS "Loja",
               r.tipo_operacao AS "Operação",
               r.fornecedor AS "Fornecedor",
               r.conferente AS "Conferente",
               COUNT(DISTINCT r.numero_romaneio) AS "Romaneios",
               COALESCE(SUM(i.quantidade), 0) AS "Quantidade",
               COALESCE(SUM(i.valor_total), 0) AS "Valor"
        {joins}{where_sql}{grouping}
        ORDER BY SUM(i.valor_total) DESC
        LIMIT {placeholder} OFFSET {placeholder}
    """
    return count_query, tuple(params), page_query, tuple(params) + (limit, offset)
