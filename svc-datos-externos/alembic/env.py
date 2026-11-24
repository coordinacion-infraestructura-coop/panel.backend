import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy import pool

from app.config import settings
from app.database import Base

# Importar todos los modelos para que Alembic los detecte
from app.geo_censo.models import ExtGeoCenso
from app.fuentes_oficiales.models import (
    ExtEquipamiento,
    ExtEstadisticaVital,
    ExtEstDepartamento,
    ExtEstGobiernoLocal,
    ExtEstPoligono,
    ExtFuentesOficialesSyncLog,
    ExtRenabapBarrio,
)
from app.gobierno.models import ExtGobEnte, ExtGobLocalidad, ExtGobSyncLog
from app.gob_politico.models import (  # noqa: F401
    ExtGobCircuitoLocalidad,
    ExtGobEleccionCircuito,
    ExtGobEleccionCopia,
    ExtGobEleccionMunicipal,
    ExtGobIntendente,
    ExtPrivPadronPolitico,
)
from app.gob_gestion.models import (  # noqa: F401
    ExtGobConvenio,
    ExtGobObra,
    ExtGobReunion,
    ExtGobVisita,
    ExtGobVisitaGobernador,
)
from app.gob_fondos.models import (  # noqa: F401
    ExtGobCregCuota,
    ExtGobFfedCopa,
    ExtGobFfedEtapa,
    ExtGobFondoAmbiental,
    ExtGobFondoValor,
    ExtGobFpermEtapa,
    ExtGobFpermLocalidad,
    ExtGobFpermPrestamo,
)
from app.acciones_territorio.models import (  # noqa: F401
    ExtAtAccion,
    ExtAtAccionEstadoHist,
    ExtAtAnuncio,
    ExtAtAnuncioTerritorio,
    ExtAtEjeRegla,
    ExtAtSyncLog,
)
from app.gob_privada.models import ExtGobAnuncio, ExtGobAtpHistorico, ExtGobFocom  # noqa: F401
from app.gob_transferencias.models import (
    ExtGobCopa,
    ExtGobEmpleados,
    ExtGobFodemep,
    ExtGobFodemepEstado,
    ExtGobFofindes,
    ExtGobFommep,
)
from app.transferencias.models import ExtTransferencia, ExtTransferenciaSyncLog

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=settings.database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection):
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    connectable = create_async_engine(
        settings.database_url,
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
